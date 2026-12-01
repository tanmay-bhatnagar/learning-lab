import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import type { Model, Message, Settings } from '../src/api/types';
import type { TopicSession } from '../src/hooks/useTopicSession';
import { useActivity } from '../src/hooks/useActivity';
import { useMessageReprocessing } from '../src/hooks/useMessageReprocessing';
import type { MessageReprocessDraft } from '../src/components/MessageReprocessEditor';
import { installFakeApi } from './fakeApi';
import { activityLedger, jsonResponse, ndjsonResponse, stubFetch, useLedgerActivity } from './hookHarness';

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
  await waitFor(() => expect(requestSignal).toBeDefined());

  await act(async () => result.current.stop());

  expect(requestSignal?.aborted).toBe(true);
  expect(session.refreshCanonicalHistory).toHaveBeenCalledOnce();
  expect(result.current.isGenerating).toBe(false);
  await act(async () => generation);
  expect(streamController).toBeDefined();
  expect(setError).toHaveBeenLastCalledWith('Response stopped. Saved answer versions refreshed.');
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
  const setError = vi.fn();
  const { result, unmount } = renderHook(() =>
    useMessageReprocessing('topic-a', 'default', settings, [model], {}, 'idle', session, setError, activityApi),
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
  const setError = vi.fn();
  const { result, rerender } = renderHook(
    ({ topic, conversation }: { topic: string; conversation: string }) =>
      useMessageReprocessing(topic, conversation, settings, [model], {}, 'idle', session, setError, activityApi),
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

const importedQuestion = {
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

type HookArgs = {
  topic: string;
  conversation: string;
  session: TopicSession;
  models: Model[];
};

function renderReprocessing(initial: Partial<HookArgs> = {}) {
  const ledger = activityLedger();
  const setError = vi.fn();
  const session = initial.session ?? makeSession();
  const view = renderHook(
    (args: HookArgs) => {
      const activity = useLedgerActivity(ledger);
      return useMessageReprocessing(
        args.topic,
        args.conversation,
        settings,
        args.models,
        {},
        activity.activity,
        args.session,
        setError,
        activity,
      );
    },
    { initialProps: { topic: 'topic-a', conversation: 'default', models: [model], ...initial, session } },
  );
  return { ...view, ledger, setError, session };
}

const isReprocess = (call: { path: string }) => call.path.endsWith('/reprocess');

describe('useMessageReprocessing guards', () => {
  test.each<[string, Partial<HookArgs>, MessageReprocessDraft]>([
    ['a legacy history without versioning', { session: makeSession({ versioning: null }) }, draft],
    ['an imported summary target', { session: makeSession({ messages: [importedQuestion] }) }, draft],
    [
      'a target off the active path',
      {
        session: makeSession({
          versioning: {
            session_revision: revision,
            active_path_id: activePathId,
            paths: [{ id: activePathId, message_ids: [] }],
            versions: [],
          },
        }),
      },
      draft,
    ],
    ['a topic that is not ready', { session: makeSession({ topicReady: false }) }, draft],
    ['no installed model', { models: [] }, draft],
    ['a blank question', {}, { ...draft, question: '   ' }],
  ])('%s cannot start regeneration', async (_name, initial, attempt) => {
    const { calls } = stubFetch(() => jsonResponse({}));
    const { result, ledger } = renderReprocessing(initial);

    let started!: boolean;
    await act(async () => {
      started = await result.current.generate(questionId, attempt);
    });

    expect(started).toBe(false);
    expect(calls).toHaveLength(0);
    expect(result.current.isGenerating).toBe(false);
    expect(ledger.ends).toBe(0);
  });

  test('a busy workspace cannot start regeneration', async () => {
    const { calls } = stubFetch(() => jsonResponse({}));
    const activityApi = { begin: vi.fn(() => false), end: vi.fn() };
    const { result } = renderHook(() =>
      useMessageReprocessing(
        'topic-a',
        'default',
        settings,
        [model],
        {},
        'uploading',
        makeSession(),
        vi.fn(),
        activityApi,
      ),
    );

    await act(async () => {
      await expect(result.current.generate(questionId, draft)).resolves.toBe(false);
    });

    expect(activityApi.begin).toHaveBeenCalledWith('send');
    expect(calls).toHaveLength(0);
    expect(activityApi.end).not.toHaveBeenCalled();
  });

  test('a same-tick second regeneration is refused', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const { result, ledger } = renderReprocessing();

    let first!: Promise<boolean>;
    let second!: Promise<boolean>;
    act(() => {
      first = result.current.generate(questionId, draft);
      second = result.current.generate(questionId, draft);
    });
    await expect(second).resolves.toBe(false);
    await act(async () => {
      stream.send(makeDoneEvent());
      stream.close();
    });

    await expect(first).resolves.toBe(true);
    expect(calls.filter(isReprocess)).toHaveLength(1);
    expect(ledger).toEqual({ begun: ['send'], ends: 1 });
  });
});

describe('useMessageReprocessing outcomes', () => {
  test('a refusal reports the server detail, reconciles history and returns false', async () => {
    stubFetch(() => jsonResponse({ detail: 'Conversation history changed. Reload it first.' }, 409));
    const { result, setError, session, ledger } = renderReprocessing();

    let completed!: boolean;
    await act(async () => {
      completed = await result.current.generate(questionId, draft);
    });

    expect(completed).toBe(false);
    expect(setError).toHaveBeenCalledWith('Conversation history changed. Reload it first.');
    expect(session.refreshCanonicalHistory).toHaveBeenCalledOnce();
    expect(result.current).toMatchObject({ isGenerating: false, events: [], candidateQuestionId: '' });
    expect(ledger.ends).toBe(1);
  });

  test('a failed history refresh after completion returns false and keeps the candidate visible', async () => {
    const stream = ndjsonResponse();
    stubFetch(() => stream.response);
    const session = makeSession({ refreshCanonicalHistory: vi.fn(async () => false) });
    const { result } = renderReprocessing({ session });

    let generation!: Promise<boolean>;
    act(() => {
      generation = result.current.generate(questionId, draft);
    });
    await act(async () => {
      stream.send({ type: 'token', text: 'Candidate answer' });
      stream.send(makeDoneEvent());
      stream.close();
    });

    await expect(generation).resolves.toBe(false);
    expect(result.current.candidateQuestionId).toBe(questionId);
    expect(result.current.events.map((event) => event.type)).toEqual(['token', 'done']);

    act(() => result.current.clearEvents());
    expect(result.current).toMatchObject({ events: [], candidateQuestionId: '' });
  });

  test('events that arrive after a conversation switch are not shown, and no error is reported', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const { result, rerender, setError, session, ledger } = renderReprocessing();
    let generation!: Promise<boolean>;
    act(() => {
      generation = result.current.generate(questionId, draft);
    });
    await act(async () => stream.send({ type: 'token', text: 'Old conversation ' }));
    await waitFor(() => expect(result.current.events).toHaveLength(1));

    rerender({ topic: 'topic-a', conversation: 'other', session, models: [model] });
    expect(calls[0].signal?.aborted).toBe(true);
    expect(result.current).toMatchObject({ events: [], isGenerating: false, candidateQuestionId: null });
    await act(async () => {
      stream.send({ type: 'token', text: 'late text' });
      stream.send({ type: 'error', message: 'Old conversation failed.' });
      await generation;
    });

    expect(result.current.events).toEqual([]);
    expect(setError).not.toHaveBeenCalled();
    expect(session.refreshCanonicalHistory).not.toHaveBeenCalled();
    expect(ledger.ends).toBe(1);
  });
});

describe('useMessageReprocessing request ownership', () => {
  test('its own request guard refuses a same-tick second regeneration even when the activity API admits it', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const session = makeSession();
    const setError = vi.fn();
    const { result } = renderHook(() =>
      useMessageReprocessing('topic-a', 'default', settings, [model], {}, 'idle', session, setError, activityApi),
    );

    let first!: Promise<boolean>;
    let second!: Promise<boolean>;
    act(() => {
      first = result.current.generate(questionId, draft);
      second = result.current.generate(questionId, draft);
    });
    await expect(second).resolves.toBe(false);
    await act(async () => {
      stream.send(makeDoneEvent());
      stream.close();
      await first;
    });

    expect(calls.filter(isReprocess)).toHaveLength(1);
    expect(activityApi.begin).toHaveBeenCalledOnce();
  });
});
