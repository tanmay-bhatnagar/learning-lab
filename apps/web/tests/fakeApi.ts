import { act } from '@testing-library/react';
import { vi } from 'vitest';
import type {
  Context,
  Conversation,
  LabFile,
  Message,
  MessageRetrieval,
  Model,
  Settings,
  StreamEvent,
  Topic,
} from '../src/api/types';

export type StreamScript = (body: Record<string, unknown>, signal: AbortSignal) => AsyncIterable<StreamEvent>;

/** One observed request; `path` excludes the `/api` prefix, `body` is parsed JSON or the original FormData. */
export type FakeRequest = { method: string; path: string; search: string; body?: unknown };

/** Selects requests by method (any when omitted) and an exact `/api`-less path or a pattern. */
export type RouteMatch = { method?: string; path: string | RegExp };

export type PausedRequest = {
  /** Resolves once a matching request has arrived and is held. */
  reached: Promise<void>;
  /** Lets the held request continue to its normal response. */
  release: () => void;
};

export type FakeApiOptions = {
  topics?: Topic[];
  messages?: Record<string, Message[]>;
  files?: Record<string, LabFile[]>;
  topicGoals?: Record<string, string>;
  settings?: Partial<Settings>;
  models?: Model[];
  modelsError?: string;
  chatStatus?: number;
  topicLoadDelayMs?: number;
  stream?: StreamScript;
  onSettingsPut?: (settings: Settings) => Settings | void;
  onLearningGoalPut?: (topic: string, goal: string) => void;
};

const defaultSettings: Settings = {
  model: 'qwen3.5:9b-q4_K_M',
  context_limit: 32768,
  parser: 'docling',
  embedding_model: 'nomic-embed-text',
  retrieval_top_k: 6,
};

const defaultModel: Model = {
  id: 'qwen3.5:9b-q4_K_M',
  name: 'qwen3.5:9b-q4_K_M',
  display_name: 'Qwen 3.5 · 9B',
  thinking: { type: 'toggle' },
};

const defaultTopics: Topic[] = [
  { id: 'topic-a', name: 'Topic A', learning_goal: 'Learn A' },
  { id: 'topic-b', name: 'Topic B', learning_goal: 'Learn B' },
];

export const readyFile = (id: string, name: string): LabFile => ({
  id,
  name,
  status: 'ready',
  parser: 'docling',
  index_status: 'ready',
  index_mode: 'hybrid',
  page_count: 3,
  asset_count: 0,
  assets: [
    {
      id: 'page_000001',
      name: `${id}.page_000001.png`,
      kind: 'page',
      page: 1,
      bbox: null,
      caption: null,
      doc_ref: null,
    },
  ],
  warnings: [],
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

async function* defaultStream(body: Record<string, unknown>, signal: AbortSignal): AsyncIterable<StreamEvent> {
  const message = String(body.message ?? '');
  yield { type: 'thinking', text: 'Considering…' };
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  yield { type: 'token', text: `Echo: ${message}` };
  yield {
    type: 'done',
    model: String(body.model ?? defaultSettings.model),
    context: { used: 100, limit: Number(body.context_limit ?? defaultSettings.context_limit) },
    retrieval: { mode: 'none', warning: null, citations: [] },
  };
}

function parsePath(url: string): { pathname: string; search: string } {
  const parsed = new URL(url, 'http://test.local');
  return { pathname: parsed.pathname, search: parsed.search };
}

function abortError(): DOMException {
  return new DOMException('The operation was aborted.', 'AbortError');
}

function routeMatches(match: RouteMatch, method: string, path: string): boolean {
  if (match.method && match.method.toUpperCase() !== method) return false;
  return typeof match.path === 'string' ? match.path === path : match.path.test(path);
}

function requestBody(body: BodyInit | null | undefined): unknown {
  if (typeof body !== 'string') return body ?? undefined;
  try {
    return JSON.parse(body);
  } catch {
    return body;
  }
}

export function createFakeApi(options: FakeApiOptions = {}) {
  const topics = [...(options.topics ?? defaultTopics)];
  const messages: Record<string, Message[]> = { ...(options.messages ?? {}) };
  const conversations: Record<string, Conversation[]> = {};
  const conversationMessages: Record<string, Message[]> = {};
  const files: Record<string, LabFile[]> = {
    'topic-a': [readyFile('file-1', 'paper-a.pdf')],
    'topic-b': [readyFile('file-2', 'paper-b.pdf')],
    ...(options.files ?? {}),
  };
  const topicGoals: Record<string, string> = {};
  for (const topic of topics) {
    topicGoals[topic.id] = topic.learning_goal ?? options.topicGoals?.[topic.id] ?? '';
  }
  Object.assign(topicGoals, options.topicGoals ?? {});
  let settings: Settings = { ...defaultSettings, ...options.settings };
  let models = options.models ?? [defaultModel];
  const modelsError = options.modelsError;
  const chatStatus = options.chatStatus ?? 200;
  let streamScript: StreamScript = options.stream ?? defaultStream;
  let onSettingsPut = options.onSettingsPut;
  let onLearningGoalPut = options.onLearningGoalPut;
  const topicLoadDelayMs = options.topicLoadDelayMs ?? 0;
  const delayTopicLoad = () =>
    topicLoadDelayMs > 0 ? new Promise((resolve) => setTimeout(resolve, topicLoadDelayMs)) : Promise.resolve();
  let pendingFilesPause: string | null = null;
  let filesGetRelease: (() => void) | null = null;
  let pendingModelsPause = false;
  let modelsGetRelease: (() => void) | null = null;
  let pendingGoalPause: string | null = null;
  let goalPutRelease: (() => void) | null = null;
  let chatStreamPaused = false;
  let chatStreamRelease: (() => void) | null = null;
  let topicPostCount = 0;
  let uploadCount = 0;
  const requests: FakeRequest[] = [];
  const failures: Array<RouteMatch & { status: number; detail: string }> = [];
  const pauses: Array<RouteMatch & { arrive: () => void; held: Promise<void> }> = [];
  const markdownByFile: Record<string, string> = {
    'file-1': '# Paper A\n\nContent from A.',
    'file-2': '# Paper B\n\nContent from B.',
  };

  for (const topic of topics) {
    messages[topic.id] ??= [{ role: 'user', content: `Hello from ${topic.name}` }];
    conversations[topic.id] = [{ id: 'default', title: 'Main chat' }];
  }

  const fetchImpl = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const { pathname } = parsePath(url);
    const method = (init?.method ?? 'GET').toUpperCase();
    const apiPath = pathname.replace(/^\/api/, '') || '/';
    const signal = init?.signal;
    requests.push({ method, path: apiPath, search: parsePath(url).search, body: requestBody(init?.body) });
    if (signal?.aborted) throw abortError();

    const failureIndex = failures.findIndex((failure) => routeMatches(failure, method, apiPath));
    const failure = failureIndex >= 0 ? failures.splice(failureIndex, 1)[0] : null;
    const pauseIndex = pauses.findIndex((pause) => routeMatches(pause, method, apiPath));
    if (pauseIndex >= 0) {
      const [pause] = pauses.splice(pauseIndex, 1);
      pause.arrive();
      await new Promise<void>((resolve, reject) => {
        void pause.held.then(resolve);
        signal?.addEventListener('abort', () => reject(abortError()), { once: true });
      });
    }
    if (failure) return jsonResponse({ detail: failure.detail }, failure.status);

    if (apiPath === '/topics' && method === 'GET') {
      return jsonResponse({ topics: topics.map(({ id, name }) => ({ id, name })) });
    }
    if (apiPath === '/topics' && method === 'POST') {
      topicPostCount += 1;
      const body = JSON.parse(String(init?.body ?? '{}')) as { name: string };
      const created = { id: `topic-${topics.length + 1}`, name: body.name };
      topics.push(created);
      messages[created.id] = [];
      files[created.id] = [];
      topicGoals[created.id] = '';
      conversations[created.id] = [{ id: 'default', title: 'Main chat' }];
      return jsonResponse(created);
    }
    if (apiPath === '/models' && method === 'GET') {
      const responseModels = models;
      if (pendingModelsPause) {
        pendingModelsPause = false;
        await new Promise<void>((resolve) => {
          modelsGetRelease = resolve;
        });
      }
      return jsonResponse({ models: responseModels, ...(modelsError ? { error: modelsError } : {}) });
    }
    if (apiPath === '/settings' && method === 'GET') {
      return jsonResponse(settings);
    }
    if (apiPath === '/settings' && method === 'PUT') {
      const body = JSON.parse(String(init?.body ?? '{}')) as Settings;
      const saved = onSettingsPut?.(body) ?? body;
      settings = { ...settings, ...saved };
      return jsonResponse(settings);
    }

    const topicMatch = apiPath.match(/^\/topics\/([^/]+)(\/.*)?$/);
    if (!topicMatch) return jsonResponse({ detail: 'Not found' }, 404);
    const topicId = decodeURIComponent(topicMatch[1]);
    const rest = topicMatch[2] ?? '';
    const conversationMatch = rest.match(/^\/conversations\/([^/]+)(\/.*)?$/);
    if (rest === '/conversations' && method === 'GET') {
      return jsonResponse({ conversations: conversations[topicId] ?? [] });
    }
    if (rest === '/conversations' && method === 'POST') {
      const body = JSON.parse(String(init?.body ?? '{}')) as { title: string };
      const record = { id: `chat-${(conversations[topicId] ?? []).length}`, title: body.title };
      conversations[topicId] = [...(conversations[topicId] ?? []), record];
      conversationMessages[`${topicId}:${record.id}`] = [];
      return jsonResponse(record);
    }
    if (conversationMatch) {
      const id = decodeURIComponent(conversationMatch[1]);
      const tail = conversationMatch[2] ?? '';
      if (tail === '' && method === 'PATCH') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { title: string };
        const updated = { id, title: body.title };
        conversations[topicId] = (conversations[topicId] ?? []).map((entry) => (entry.id === id ? updated : entry));
        return jsonResponse(updated);
      }
      if (tail === '/messages' && method === 'GET') {
        if (!(conversations[topicId] ?? []).some((entry) => entry.id === id)) {
          return jsonResponse({ detail: 'Conversation not found.' }, 404);
        }
        await delayTopicLoad();
        return jsonResponse({
          messages: id === 'default' ? (messages[topicId] ?? []) : (conversationMessages[`${topicId}:${id}`] ?? []),
          context: { used: 50, limit: settings.context_limit },
        });
      }
    }

    if (rest === '' && method === 'GET') {
      await delayTopicLoad();
      const topic = topics.find((t) => t.id === topicId);
      if (!topic) return jsonResponse({ detail: 'Topic missing' }, 404);
      return jsonResponse({ ...topic, learning_goal: topicGoals[topicId] ?? '' });
    }
    if (rest === '/messages' && method === 'GET') {
      await delayTopicLoad();
      return jsonResponse({ messages: messages[topicId] ?? [], context: { used: 50, limit: settings.context_limit } });
    }
    if (rest === '/files' && method === 'GET') {
      const responseFiles = [...(files[topicId] ?? [])];
      await delayTopicLoad();
      if (pendingFilesPause === topicId) {
        pendingFilesPause = null;
        await new Promise<void>((resolve) => {
          filesGetRelease = resolve;
        });
      }
      return jsonResponse({ files: responseFiles });
    }
    if (rest === '/files' && method === 'POST') {
      const form = init?.body as FormData;
      const file = form.get('file') as File;
      const parser = String(form.get('parser') ?? 'docling');
      uploadCount += 1;
      const record = readyFile(`upload-${uploadCount}`, file.name);
      record.parser = parser;
      files[topicId] = [...(files[topicId] ?? []), record];
      markdownByFile[record.id] = `# ${file.name}\n\nUploaded content.`;
      return jsonResponse(record);
    }
    if (rest === '/learning-goal' && method === 'PUT') {
      if (pendingGoalPause === topicId) {
        pendingGoalPause = null;
        await new Promise<void>((resolve) => {
          goalPutRelease = resolve;
        });
      }
      const body = JSON.parse(String(init?.body ?? '{}')) as { learning_goal: string };
      topicGoals[topicId] = body.learning_goal;
      onLearningGoalPut?.(topicId, body.learning_goal);
      return jsonResponse({ learning_goal: body.learning_goal });
    }
    if ((rest === '/chat' || (conversationMatch && conversationMatch[2] === '/chat')) && method === 'POST') {
      if (chatStatus !== 200) return jsonResponse({ detail: 'Prompt does not fit.' }, chatStatus);
      const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
      const chatSignal = signal ?? new AbortController().signal;
      const encoder = new TextEncoder();
      async function* maybePausedStream() {
        let pausedOnce = false;
        for await (const event of streamScript(body, chatSignal)) {
          yield event;
          if (chatStreamPaused && !pausedOnce) {
            chatStreamPaused = false;
            pausedOnce = true;
            await new Promise<void>((resolve) => {
              chatStreamRelease = resolve;
              chatSignal.addEventListener('abort', () => resolve(), { once: true });
            });
          }
        }
      }
      const streamBody = new ReadableStream({
        async start(controller) {
          try {
            for await (const event of maybePausedStream()) {
              if (chatSignal.aborted) {
                controller.error(new DOMException('Aborted', 'AbortError'));
                return;
              }
              controller.enqueue(encoder.encode(`${JSON.stringify(event)}\n`));
              await new Promise((resolve) => setTimeout(resolve, 0));
            }
            controller.close();
          } catch (error) {
            controller.error(error);
          }
        },
      });
      return new Response(streamBody, { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } });
    }

    const fileMatch = rest.match(/^\/files\/([^/]+)(\/.*)?$/);
    if (fileMatch) {
      const fileId = decodeURIComponent(fileMatch[1]);
      const fileRest = fileMatch[2] ?? '';
      if (fileRest === '/markdown' && method === 'GET') {
        return jsonResponse({ markdown: markdownByFile[fileId] ?? '# Empty\n' });
      }
    }

    return jsonResponse({ detail: `Unhandled ${method} ${apiPath}` }, 404);
  };

  return {
    fetch: fetchImpl,
    get settings() {
      return settings;
    },
    set settings(value: Settings) {
      settings = value;
    },
    get topics() {
      return topics;
    },
    get messages() {
      return messages;
    },
    get files() {
      return files;
    },
    get topicGoals() {
      return topicGoals;
    },
    setStream(script: StreamScript) {
      streamScript = script;
    },
    setModels(value: Model[]) {
      models = value;
    },
    pauseNextModelsGet() {
      pendingModelsPause = true;
    },
    releaseModelsGet() {
      modelsGetRelease?.();
      modelsGetRelease = null;
    },
    setOnSettingsPut(handler: (settings: Settings) => Settings | void) {
      onSettingsPut = handler;
    },
    setOnLearningGoalPut(handler: (topic: string, goal: string) => void) {
      onLearningGoalPut = handler;
    },
    setMarkdown(fileId: string, markdown: string) {
      markdownByFile[fileId] = markdown;
    },
    removeFile(topicId: string, fileId: string) {
      files[topicId] = (files[topicId] ?? []).filter((f) => f.id !== fileId);
    },
    pauseNextFilesGet(topicId: string) {
      pendingFilesPause = topicId;
    },
    releaseFilesGet() {
      filesGetRelease?.();
      filesGetRelease = null;
    },
    pauseNextGoalPut(topicId: string) {
      pendingGoalPause = topicId;
    },
    releaseGoalPut() {
      goalPutRelease?.();
      goalPutRelease = null;
    },
    pauseNextChatStream() {
      chatStreamPaused = true;
    },
    releaseChatStream() {
      chatStreamRelease?.();
      chatStreamRelease = null;
    },
    get topicPostCount() {
      return topicPostCount;
    },
    /** Every request received, in arrival order, including ones that later fail or are aborted. */
    get requests(): readonly FakeRequest[] {
      return requests;
    },
    requestsTo(match: RouteMatch): FakeRequest[] {
      return requests.filter((request) => routeMatches(match, request.method, request.path));
    },
    /** Answers the next matching request to arrive with `{detail}` and the given HTTP status, as the backend does. */
    failNext(match: RouteMatch, status: number, detail: string) {
      failures.push({ ...match, status, detail });
    },
    /** Holds the next matching request until released; an abort while held rejects it like browser fetch. */
    pauseNext(match: RouteMatch): PausedRequest {
      let arrive = () => {};
      let release = () => {};
      const reached = new Promise<void>((resolve) => {
        arrive = resolve;
      });
      const held = new Promise<void>((resolve) => {
        release = resolve;
      });
      pauses.push({ ...match, arrive, held });
      return { reached, release };
    },
  };
}

/** Lets pending fetch continuations and the React updates they schedule finish inside act(). */
export async function settle(rounds = 5) {
  for (let round = 0; round < rounds; round += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

export function installFakeApi(options?: FakeApiOptions) {
  const fake = createFakeApi(options);
  vi.stubGlobal('fetch', fake.fetch);
  return fake;
}

export function pdfFile(name: string, content = '%PDF-1.4 test'): File {
  return new File([content], name, { type: 'application/pdf' });
}

export type { MessageRetrieval, Context };
