import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import type { Model, Message, Settings } from '../src/api/types';
import type { TopicSession } from '../src/hooks/useTopicSession';
import { useActivity } from '../src/hooks/useActivity';
import { useMessageReprocessing } from '../src/hooks/useMessageReprocessing';
import type { MessageReprocessDraft } from '../src/components/MessageReprocessEditor';
import { installFakeApi } from './fakeApi';

const questionId = '22222222-2222-4222-8222-222222222222';
const activePathId = '11111111-1111-4111-8111-111111111111';
const revision = 'a'.repeat(64);
const question: Message & { id: string } = {
  id: questionId,
  role: 'user',
  content: 'Original question',
  file_ids: ['paper-id'],
};
const settings: Settings = {
  model: 'model-a',
  context_limit: 4096,
  parser: 'docling',
  embedding_model: 'embedding-a',
  retrieval_top_k: 6,
};
const model: Model = {
  id: 'model-a',
  name: 'Model A',
  display_name: 'Model A',
  thinking: { type: 'toggle' },
};
const draft: MessageReprocessDraft = {
  question: 'Explain the revised question',
  file_ids: ['paper-id', 'second-paper'],
  extra_search: true,
};

function makeSession(overrides: Partial<TopicSession> = {}): TopicSession {
  return {
    input: 'Unsent main-chat draft',
    messages: [question],
    files: [],
    selected: ['composer-file'],
    context: {},
    learningGoal: '',
    goalDraft: '',
    goalNotice: '',
    topicReady: true,
    topicLoading: false,
    versioning: {
      session_revision: revision,
      active_path_id: activePathId,
      paths: [{ id: activePathId, message_ids: [questionId] }],
      versions: [],
    },
    dispatch: vi.fn(),
    refreshCanonicalHistory: vi.fn(async () => true),
    setInput: vi.fn(),
    ...overrides,
  } as unknown as TopicSession;
}

function makeDoneEvent() {
  return {
    type: 'done',
    model: 'model-a',
    context: { used: 12, limit: 4096 },
    retrieval: { mode: 'none', warning: null, citations: [] },
  };
}

function streamResponseWithOpenBody(onController: (controller: ReadableStreamDefaultController<Uint8Array>) => void) {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode('{"type":"thinking","text":"Working"}\n'));
        controller.enqueue(encoder.encode('{"type":"token","text":"Candidate"}\n'));
        onController(controller);
      },
    }),
    { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } },
  );
}

test('generates from canonical IDs, keeps the composer untouched, and refreshes after completion', async () => {
  installFakeApi();
  const originalFetch = globalThis.fetch;
  const requests: { url: string; body: Record<string, unknown>; signal: AbortSignal }[] = [];
  let streamController: ReadableStreamDefaultController<Uint8Array> | undefined;
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (url.endsWith('/topics/topic-a/conversations/default/reprocess')) {
      requests.push({
        url,
        body: JSON.parse(String(init?.body)) as Record<string, unknown>,
        signal: init?.signal as AbortSignal,
      });
      return streamResponseWithOpenBody((controller) => {
        streamController = controller;
      });
    }
    return originalFetch(input, init);
  });
  const session = makeSession();
  const setError = vi.fn();
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useMessageReprocessing(
      'topic-a',
      'default',
      settings,
      [model],
      {},
      activity.activity,
      session,
      setError,
      activity,
    );
  });

  let generation!: Promise<boolean>;
  act(() => {
    generation = result.current.generate(questionId, draft);
  });
  await waitFor(() => expect(result.current.events.some((event) => event.type === 'token')).toBe(true));

  expect(requests).toHaveLength(1);
  expect(requests[0].body).toMatchObject({
    request_id: expect.stringMatching(/^[0-9a-f-]{36}$/i),
    target_message_id: questionId,
    path_id: activePathId,
    session_revision: revision,
    question: draft.question,
    file_ids: draft.file_ids,
    model: 'model-a',
    context_limit: 4096,
    think: false,
    extra_search: true,
  });
  expect(result.current.isGenerating).toBe(true);
  expect(session.input).toBe('Unsent main-chat draft');
  expect(session.selected).toEqual(['composer-file']);
  expect(session.dispatch).not.toHaveBeenCalled();
  expect(session.refreshCanonicalHistory).not.toHaveBeenCalled();

  const encoder = new TextEncoder();
  act(() => {
    streamController?.enqueue(encoder.encode(`${JSON.stringify(makeDoneEvent())}\n`));
    streamController?.close();
  });
  await act(async () => generation);

  expect(session.refreshCanonicalHistory).toHaveBeenCalledOnce();
  expect(result.current.isGenerating).toBe(false);
  expect(setError).not.toHaveBeenCalled();
});

test('an accepted JSON replay refreshes canonical history without retrying inference', async () => {
  installFakeApi();
  const originalFetch = globalThis.fetch;
  const requests: Record<string, unknown>[] = [];
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (url.endsWith('/topics/topic-a/conversations/default/reprocess')) {
      requests.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
      return new Response(
        JSON.stringify({
          already_accepted: true,
          operation_id: '33333333-3333-4333-8333-333333333333',
          status: 'completed',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    return originalFetch(input, init);
  });
  const session = makeSession();
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useMessageReprocessing(
      'topic-a',
      'default',
      settings,
      [model],
      {},
      activity.activity,
      session,
      vi.fn(),
      activity,
    );
  });

  await act(async () => result.current.generate(questionId, draft));

  expect(requests).toHaveLength(1);
  expect(result.current.events).toEqual([]);
  expect(session.refreshCanonicalHistory).toHaveBeenCalledOnce();
});

test('Stop aborts the owned request and waits for canonical reconciliation', async () => {
  installFakeApi();
  const originalFetch = globalThis.fetch;
  let requestSignal: AbortSignal | undefined;
  let streamController: ReadableStreamDefaultController<Uint8Array> | undefined;
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (url.endsWith('/topics/topic-a/conversations/default/reprocess')) {
      requestSignal = init?.signal as AbortSignal;
      return streamResponseWithOpenBody((controller) => {
        streamController = controller;
        requestSignal?.addEventListener('abort', () => {
          try {
            controller.error(new DOMException('Aborted', 'AbortError'));
          } catch {
            // The stream may already be closed if Stop follows a completed response.
          }
        });
      });
    }
    return originalFetch(input, init);
  });
  const session = makeSession();
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useMessageReprocessing(
      'topic-a',
      'default',
      settings,
      [model],
      {},
      activity.activity,
      session,
      vi.fn(),
      activity,
    );
  });

  let generation!: Promise<boolean>;
  act(() => {
    generation = result.current.generate(questionId, draft);
  });
  await waitFor(() => expect(requestSignal).toBeDefined());

  await act(async () => result.current.stop());

  expect(requestSignal?.aborted).toBe(true);
  expect(session.refreshCanonicalHistory).toHaveBeenCalledOnce();
  expect(result.current.isGenerating).toBe(false);
  await act(async () => generation);
  expect(streamController).toBeDefined();
});

test('unmount abort settles regeneration without starting a history refresh afterward', async () => {
  installFakeApi();
  let requestSignal: AbortSignal | undefined;
  vi.stubGlobal('fetch', (_input: RequestInfo | URL, init?: RequestInit) => {
    requestSignal = init?.signal as AbortSignal;
    return new Promise<Response>((_resolve, reject) => {
      requestSignal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), {
        once: true,
      });
    });
  });
  const refreshCanonicalHistory = vi.fn(async () => true);
  const session = makeSession({ refreshCanonicalHistory });
  const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
  const { result, unmount } = renderHook(() =>
    useMessageReprocessing('topic-a', 'default', settings, [model], {}, 'idle', session, vi.fn(), activityApi),
  );

  let generation!: Promise<boolean>;
  act(() => {
    generation = result.current.generate(questionId, draft);
  });
  await waitFor(() => expect(requestSignal).toBeDefined());
  unmount();
  await act(async () => generation);

  expect(requestSignal?.aborted).toBe(true);
  expect(refreshCanonicalHistory).not.toHaveBeenCalled();
  expect(activityApi.end).toHaveBeenCalledOnce();
});

test('a topic or conversation switch does not refresh the old regeneration history', async () => {
  installFakeApi();
  let requestSignal: AbortSignal | undefined;
  vi.stubGlobal('fetch', (_input: RequestInfo | URL, init?: RequestInit) => {
    requestSignal = init?.signal as AbortSignal;
    return new Promise<Response>((_resolve, reject) => {
      requestSignal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), {
        once: true,
      });
    });
  });
  const refreshCanonicalHistory = vi.fn(async () => true);
  const session = makeSession({ refreshCanonicalHistory });
  const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
  const { result, rerender } = renderHook(
    ({ topic, conversation }: { topic: string; conversation: string }) =>
      useMessageReprocessing(topic, conversation, settings, [model], {}, 'idle', session, vi.fn(), activityApi),
    { initialProps: { topic: 'topic-a', conversation: 'default' } },
  );

  let generation!: Promise<boolean>;
  act(() => {
    generation = result.current.generate(questionId, draft);
  });
  await waitFor(() => expect(requestSignal).toBeDefined());
  rerender({ topic: 'topic-b', conversation: 'default' });
  await act(async () => generation);

  expect(requestSignal?.aborted).toBe(true);
  expect(refreshCanonicalHistory).not.toHaveBeenCalled();
  expect(activityApi.end).toHaveBeenCalledOnce();
});

test('legacy histories and imported or hidden targets cannot start regeneration', async () => {
  installFakeApi();
  const originalFetch = globalThis.fetch;
  const fetchSpy = vi.fn(originalFetch);
  vi.stubGlobal('fetch', fetchSpy);
  const imported = {
    ...question,
    summary_import: {
      schema_version: 1 as const,
      import_id: 'b'.repeat(64),
      file_id: 'paper-id',
      revision: 'c'.repeat(64),
      section_id: 'section-1',
      summary_id: 'summary-1',
      section_title: 'Imported summary',
      model: 'model-a',
      summary_created_at: '2026-01-01T00:00:00Z',
      imported_at: '2026-01-01T00:00:00Z',
      sources: [],
    },
  };
  const session = makeSession({ versioning: null, messages: [imported] });
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useMessageReprocessing(
      'topic-a',
      'default',
      settings,
      [model],
      {},
      activity.activity,
      session,
      vi.fn(),
      activity,
    );
  });

  await act(async () => result.current.generate(questionId, draft));

  expect(fetchSpy).not.toHaveBeenCalled();
  expect(result.current.isGenerating).toBe(false);
  expect(session.refreshCanonicalHistory).not.toHaveBeenCalled();
});
