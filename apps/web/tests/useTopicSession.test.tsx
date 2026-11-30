import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { useActivity } from '../src/hooks/useActivity';
import { useTopicSession } from '../src/hooks/useTopicSession';
import { installFakeApi } from './fakeApi';
import {
  activityLedger,
  deferred,
  jsonResponse,
  labFile,
  pendingUntilAborted,
  stubFetch,
  submitEvent,
  useLedgerActivity,
  type FetchCall,
} from './hookHarness';

beforeEach(() => {
  localStorage.clear();
});

test('a stale rename response cannot clear the current topic mutation state', async () => {
  installFakeApi();
  const originalFetch = globalThis.fetch;
  const firstRename = deferred<Response>();
  const secondRename = deferred<Response>();
  const renameSignals: AbortSignal[] = [];
  const setError = vi.fn();
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === 'PATCH') {
      renameSignals.push(init.signal as AbortSignal);
      return renameSignals.length === 1 ? firstRename.promise : secondRename.promise;
    }
    return originalFetch(input, init);
  });
  const { result, rerender } = renderHook(
    ({ topic }) => {
      const activity = useActivity();
      return useTopicSession(topic, setError, activity.activity, activity);
    },
    { initialProps: { topic: 'topic-a' } },
  );
  await waitFor(() => expect(result.current.topicReady).toBe(true));

  let first!: Promise<void>;
  act(() => {
    first = result.current.renameConversation('default', 'A title');
  });
  expect(result.current.conversationPending).toBe(true);
  rerender({ topic: 'topic-b' });
  await waitFor(() => expect(result.current.topicReady).toBe(true));
  expect(renameSignals[0].aborted).toBe(true);
  expect(result.current.conversationPending).toBe(false);

  let second!: Promise<void>;
  act(() => {
    second = result.current.renameConversation('default', 'B title');
  });
  expect(result.current.conversationPending).toBe(true);
  firstRename.resolve(new Response(JSON.stringify({ id: 'default', title: 'A title' }), { status: 200 }));
  await act(async () => first);
  expect(result.current.conversationPending).toBe(true);
  expect(result.current.conversations[0]).toEqual({ id: 'default', title: 'Main chat' });

  secondRename.resolve(new Response(JSON.stringify({ id: 'default', title: 'B title' }), { status: 200 }));
  await act(async () => second);
  expect(result.current.conversationPending).toBe(false);
  expect(result.current.conversations[0]).toEqual({ id: 'default', title: 'B title' });
});

test('adopts imported history without clearing same-conversation input and ignores another topic', async () => {
  installFakeApi();
  const setError = vi.fn();
  const { result, rerender } = renderHook(
    ({ topic }) => {
      const activity = useActivity();
      return useTopicSession(topic, setError, activity.activity, activity);
    },
    { initialProps: { topic: 'topic-a' } },
  );
  await waitFor(() => expect(result.current.topicReady).toBe(true));

  const response = deferred<void>();
  const hydrate = response.promise.then(() => {
    result.current.adoptConversationHistory('topic-a', 'default', [{ role: 'user', content: 'Saved snapshot' }], {
      used: 12,
      limit: 1000,
    });
  });
  act(() => result.current.setInput('Typed while import was pending'));
  await act(async () => {
    response.resolve();
    await hydrate;
  });
  expect(result.current.messages).toEqual([{ role: 'user', content: 'Saved snapshot' }]);
  expect(result.current.context).toEqual({ used: 12, limit: 1000 });
  expect(result.current.input).toBe('Typed while import was pending');

  rerender({ topic: 'topic-b' });
  await waitFor(() => expect(result.current.topicReady).toBe(true));
  act(() => {
    result.current.adoptConversationHistory('topic-a', 'default', [{ role: 'user', content: 'Stale snapshot' }], {});
  });
  expect(result.current.messages).not.toContainEqual({ role: 'user', content: 'Stale snapshot' });
  expect(result.current.input).toBe('');
});

test('adopts canonical version metadata with an import without clearing input or selected files', async () => {
  installFakeApi();
  const setError = vi.fn();
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useTopicSession('topic-a', setError, activity.activity, activity);
  });
  await waitFor(() => expect(result.current.topicReady).toBe(true));
  act(() => {
    result.current.setInput('Keep this unsent question');
    result.current.dispatch({ type: 'selectionChanged', selected: ['file-1'] });
  });
  const importedMessage = {
    id: '22222222-2222-4222-8222-222222222222',
    role: 'user',
    content: 'Imported learning snapshot',
  };
  const canonical = {
    messages: [importedMessage],
    context: { used: 16, limit: 4096 },
    session_revision: 'a'.repeat(64),
    active_path_id: '11111111-1111-4111-8111-111111111111',
    paths: [{ id: '11111111-1111-4111-8111-111111111111', message_ids: [importedMessage.id] }],
    versions: [],
  };

  act(() => {
    result.current.adoptConversationHistory('topic-a', 'default', canonical.messages, canonical.context, canonical);
  });

  expect(result.current.messages).toEqual([importedMessage]);
  expect(result.current.versioning).toEqual({
    session_revision: canonical.session_revision,
    active_path_id: canonical.active_path_id,
    paths: canonical.paths,
    versions: [],
  });
  expect(result.current.input).toBe('Keep this unsent question');
  expect(result.current.selected).toEqual(['file-1']);
});

test('a captured history adopter cannot update a conversation after switching within the same topic', async () => {
  installFakeApi();
  const setError = vi.fn();
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useTopicSession('topic-a', setError, activity.activity, activity);
  });
  await waitFor(() => expect(result.current.topicReady).toBe(true));
  const adoptDefaultConversation = result.current.adoptConversationHistory;

  let creation!: Promise<void>;
  act(() => {
    creation = result.current.createConversation('Second chat');
  });
  await act(async () => creation);
  await waitFor(() => expect(result.current.conversation).toBe('chat-1'));
  await waitFor(() => expect(result.current.topicReady).toBe(true));

  act(() => {
    adoptDefaultConversation('topic-a', 'default', [{ role: 'user', content: 'Old conversation snapshot' }], {});
  });
  expect(result.current.messages).not.toContainEqual({ role: 'user', content: 'Old conversation snapshot' });
});

test('loads canonical version metadata from the opt-in history projection', async () => {
  installFakeApi();
  const originalFetch = globalThis.fetch;
  const activePath = '11111111-1111-4111-8111-111111111111';
  const questionId = '22222222-2222-4222-8222-222222222222';
  const revision = 'a'.repeat(64);
  const requests: string[] = [];
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    requests.push(url);
    if (url.includes('/conversations/default/messages')) {
      return new Response(
        JSON.stringify({
          messages: [{ id: questionId, role: 'user', content: 'Explain this' }],
          context: { used: 8, limit: 1000 },
          session_revision: revision,
          active_path_id: activePath,
          paths: [{ id: activePath, message_ids: [questionId] }],
          versions: [{ question_message_id: questionId, alternatives: [] }],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    return originalFetch(input, init);
  });
  const setError = vi.fn();
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useTopicSession('topic-a', setError, activity.activity, activity);
  });

  await waitFor(() => expect(result.current.topicReady).toBe(true));
  expect(
    requests.some((url) => new URL(url, 'http://test.local').searchParams.get('include_versions') === 'true'),
  ).toBe(true);
  expect(result.current.versioning).toEqual({
    session_revision: revision,
    active_path_id: activePath,
    paths: [{ id: activePath, message_ids: [questionId] }],
    versions: [{ question_message_id: questionId, alternatives: [] }],
  });
});

test('refreshes canonical history without replacing current composer input or selected files', async () => {
  installFakeApi();
  const setError = vi.fn();
  const refreshPaths: string[] = [];
  const originalFetch = globalThis.fetch;
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    refreshPaths.push(url);
    return originalFetch(input, init);
  });
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useTopicSession('topic-a', setError, activity.activity, activity);
  });
  await waitFor(() => expect(result.current.topicReady).toBe(true));
  act(() => {
    result.current.setInput('Keep this unsent draft');
    result.current.dispatch({ type: 'selectionChanged', selected: ['file-1'] });
  });

  await act(async () => result.current.refreshCanonicalHistory());

  expect(result.current.input).toBe('Keep this unsent draft');
  expect(result.current.selected).toContain('file-1');
  expect(result.current.topicReady).toBe(true);
  expect(refreshPaths.some((path) => path.includes('include_versions=true'))).toBe(true);
});

const pathA = '11111111-1111-4111-8111-111111111111';
const pathB = '55555555-5555-4555-8555-555555555555';
const questionId = '22222222-2222-4222-8222-222222222222';
const answerA = '33333333-3333-4333-8333-333333333333';
const answerB = '44444444-4444-4444-8444-444444444444';

function versionedHistory(active: string, revision = 'a'.repeat(64)) {
  const answer = active === pathA ? answerA : answerB;
  return {
    messages: [
      { id: questionId, role: 'user', content: 'Question' },
      { id: answer, role: 'assistant', content: active === pathA ? 'Answer A' : 'Answer B' },
    ],
    context: { used: 9, limit: 4096 },
    session_revision: revision,
    active_path_id: active,
    paths: [
      { id: pathA, message_ids: [questionId, answerA] },
      { id: pathB, message_ids: [questionId, answerB] },
    ],
    versions: [
      {
        question_message_id: questionId,
        alternatives: [
          { message_id: questionId, path_id: pathA, status: 'completed', selected: active === pathA },
          { message_id: questionId, path_id: pathB, status: 'completed', selected: active === pathB },
        ],
      },
    ],
  };
}

type Route = (call: FetchCall) => Promise<Response> | Response | undefined;

function defaultTopicRoute(call: FetchCall, versioned: boolean): Response {
  const match = call.path.match(/^\/topics\/([^/]+)(\/.*)?$/);
  if (!match) return jsonResponse({ detail: 'Not found' }, 404);
  const [, topic, rest = ''] = match;
  const conversation = rest.match(/^\/conversations\/([^/]+)\/messages$/)?.[1];
  if (conversation && call.method === 'GET') {
    return jsonResponse(
      versioned
        ? versionedHistory(pathA)
        : {
            messages: [{ role: 'user', content: `${topic}/${conversation} history` }],
            context: { used: 5, limit: 4096 },
          },
    );
  }
  if (rest === '/files') return jsonResponse({ files: [labFile(`${topic}-file`)] });
  if (rest === '') return jsonResponse({ id: topic, name: topic, learning_goal: `Goal for ${topic}` });
  if (rest === '/conversations' && call.method === 'GET') {
    return jsonResponse({
      conversations: [
        { id: 'default', title: 'Main chat' },
        { id: 'chat-2', title: 'Second chat' },
      ],
    });
  }
  if (rest === '/learning-goal' && call.method === 'PUT') {
    return jsonResponse({ learning_goal: (call.body as { learning_goal: string }).learning_goal });
  }
  return jsonResponse({ detail: `Unhandled ${call.method} ${call.path}` }, 404);
}

function serveTopics(route: Route = () => undefined, versioned = false) {
  return stubFetch((call) => route(call) ?? defaultTopicRoute(call, versioned));
}

function renderSession() {
  const ledger = activityLedger();
  const setError = vi.fn();
  const view = renderHook(
    ({ topic }: { topic: string }) => {
      const activity = useLedgerActivity(ledger);
      return { session: useTopicSession(topic, setError, activity.activity, activity), activity };
    },
    { initialProps: { topic: 'topic-a' } },
  );
  return { ...view, ledger, setError };
}

const isMessagesRead = (call: FetchCall, conversation: string) =>
  call.method === 'GET' && call.path.endsWith(`/conversations/${conversation}/messages`);
const isFilesRead = (call: FetchCall) => call.method === 'GET' && call.path.endsWith('/files');

describe('useTopicSession loading', () => {
  test('loads history with versions, files, goal and the conversation catalog for the topic', async () => {
    const { calls } = serveTopics();
    const view = renderSession();

    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));

    expect(view.result.current.session).toMatchObject({
      conversation: 'default',
      messages: [{ role: 'user', content: 'topic-a/default history' }],
      context: { used: 5, limit: 4096 },
      files: [labFile('topic-a-file')],
      learningGoal: 'Goal for topic-a',
      goalDraft: 'Goal for topic-a',
      topicLoading: false,
      conversationPending: false,
      versioning: null,
    });
    expect(view.result.current.session.conversations.map((item) => item.id)).toEqual(['default', 'chat-2']);
    expect(calls.find((call) => isMessagesRead(call, 'default'))?.search).toBe('?include_versions=true');
    expect(view.setError.mock.calls).toEqual([['']]);
  });

  test('a topic switch aborts every request of the old load and ignores its late payload', async () => {
    const held: { call: FetchCall; resolve: (response: Response) => void }[] = [];
    const { calls } = serveTopics((call) =>
      call.path.startsWith('/topics/topic-a')
        ? new Promise<Response>((resolve) => held.push({ call, resolve }))
        : undefined,
    );
    const view = renderSession();
    await waitFor(() => expect(held).toHaveLength(4));

    view.rerender({ topic: 'topic-b' });
    expect(held.every(({ call }) => call.signal?.aborted)).toBe(true);
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    await act(async () => held.forEach(({ call, resolve }) => resolve(defaultTopicRoute(call, false))));

    expect(view.result.current.session).toMatchObject({
      messages: [{ role: 'user', content: 'topic-b/default history' }],
      files: [labFile('topic-b-file')],
      learningGoal: 'Goal for topic-b',
      topicReady: true,
    });
    expect(calls.filter((call) => call.path.startsWith('/topics/topic-b'))).toHaveLength(4);
  });

  test('a late failure from the previous conversation does not fail the newly selected one', async () => {
    const heldDefault = deferred<Response>();
    let defaultReads = 0;
    serveTopics((call) => (isMessagesRead(call, 'default') && ++defaultReads === 2 ? heldDefault.promise : undefined));
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    act(() => view.result.current.session.selectConversation('chat-2'));
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    act(() => view.result.current.session.selectConversation('default'));
    await waitFor(() => expect(defaultReads).toBe(2));

    act(() => view.result.current.session.selectConversation('chat-2'));
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    await act(async () => heldDefault.resolve(jsonResponse({ detail: 'Default history is unreadable.' }, 500)));

    expect(view.result.current.session).toMatchObject({
      conversation: 'chat-2',
      topicReady: true,
      messages: [{ role: 'user', content: 'topic-a/chat-2 history' }],
    });
    expect(view.setError).not.toHaveBeenCalledWith('Default history is unreadable.');
  });

  test('unmount aborts the in-flight load', async () => {
    const { calls } = serveTopics((call) => pendingUntilAborted(call.signal));
    const view = renderSession();
    await waitFor(() => expect(calls).toHaveLength(4));

    view.unmount();

    expect(calls.every((call) => call.signal?.aborted)).toBe(true);
  });

  test('a failed load is reported, and an explicit reload recovers', async () => {
    let failFiles = true;
    serveTopics((call) =>
      isFilesRead(call) && failFiles ? jsonResponse({ detail: 'Files are unavailable.' }, 503) : undefined,
    );
    const view = renderSession();
    await waitFor(() => expect(view.setError).toHaveBeenLastCalledWith('Files are unavailable.'));
    expect(view.result.current.session).toMatchObject({ topicReady: false, topicLoading: false });

    failFiles = false;
    act(() => view.result.current.session.reload());

    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    expect(view.setError).toHaveBeenLastCalledWith('');
    expect(view.result.current.session.files).toEqual([labFile('topic-a-file')]);
  });
});

describe('useTopicSession selected files', () => {
  test('restores the saved selection per conversation, keeping only files that still exist', async () => {
    localStorage.setItem('learning-lab:selected:topic-a:default', JSON.stringify(['topic-a-file', 'deleted-file']));
    localStorage.setItem('learning-lab:selected:topic-a:chat-2', JSON.stringify([]));
    serveTopics();
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    expect(view.result.current.session.selected).toEqual(['topic-a-file']);

    act(() => view.result.current.session.selectConversation('chat-2'));
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    expect(view.result.current.session.selected).toEqual([]);
    act(() => view.result.current.session.dispatch({ type: 'selectionChanged', selected: ['topic-a-file'] }));

    expect(JSON.parse(localStorage.getItem('learning-lab:selected:topic-a:chat-2') ?? 'null')).toEqual([
      'topic-a-file',
    ]);
    expect(JSON.parse(localStorage.getItem('learning-lab:selected:topic-a:default') ?? 'null')).toEqual([
      'topic-a-file',
    ]);
  });

  test('a corrupt saved selection does not block loading the history', async () => {
    localStorage.setItem('learning-lab:selected:topic-a:default', '{not json');
    serveTopics();
    const view = renderSession();

    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));

    expect(view.result.current.session.selected).toEqual([]);
    expect(view.setError.mock.calls).toEqual([['']]);
  });
});

describe('useTopicSession conversations', () => {
  test('selecting an unknown or the current conversation does not reload history', async () => {
    const { calls } = serveTopics();
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    const reads = calls.length;

    act(() => view.result.current.session.selectConversation('default'));
    act(() => view.result.current.session.selectConversation('chat-missing'));

    expect(calls).toHaveLength(reads);
    expect(view.result.current.session).toMatchObject({ conversation: 'default', topicReady: true });
  });

  test('a failed creation is reported and keeps the current conversation', async () => {
    serveTopics((call) =>
      call.method === 'POST' && call.path.endsWith('/conversations')
        ? jsonResponse({ detail: 'Conversation catalog is corrupt.' }, 500)
        : undefined,
    );
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));

    await act(async () => view.result.current.session.createConversation('  Third chat  '));

    expect(view.setError).toHaveBeenLastCalledWith('Conversation catalog is corrupt.');
    expect(view.result.current.session).toMatchObject({ conversation: 'default', conversationPending: false });
  });

  test('a blank title creates nothing', async () => {
    const { calls } = serveTopics();
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));

    await act(async () => view.result.current.session.createConversation('   '));

    expect(calls.some((call) => call.method === 'POST')).toBe(false);
  });
});

describe('useTopicSession refreshes', () => {
  test('refreshing files is blocked while another activity runs', async () => {
    const { calls } = serveTopics();
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    act(() => {
      view.result.current.activity.begin('upload');
    });
    const reads = calls.filter(isFilesRead).length;

    await act(async () => view.result.current.session.refreshFiles());

    expect(calls.filter(isFilesRead)).toHaveLength(reads);
  });

  test('a superseded file refresh cannot report its late failure', async () => {
    const first = deferred<Response>();
    let fileReads = 0;
    const { calls } = serveTopics((call) => (isFilesRead(call) && ++fileReads === 2 ? first.promise : undefined));
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));

    let older!: Promise<void>;
    act(() => {
      older = view.result.current.session.refreshFiles();
    });
    await act(async () => view.result.current.session.refreshFiles());
    expect(calls.filter(isFilesRead)[1].signal?.aborted).toBe(true);
    await act(async () => {
      first.resolve(jsonResponse({ detail: 'Old refresh failed.' }, 500));
      await older;
    });

    expect(view.setError).not.toHaveBeenCalledWith('Old refresh failed.');
  });

  test('a canonical history refresh failure for the current conversation is reported', async () => {
    let fail = false;
    serveTopics((call) =>
      fail && isMessagesRead(call, 'default') ? jsonResponse({ detail: 'History is locked.' }, 409) : undefined,
    );
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));

    fail = true;
    let refreshed: boolean | undefined;
    await act(async () => {
      refreshed = await view.result.current.session.refreshCanonicalHistory();
    });

    expect(refreshed).toBe(false);
    expect(view.setError).toHaveBeenLastCalledWith('History is locked.');
  });

  test('a superseded canonical history refresh cannot report its late failure', async () => {
    const first = deferred<Response>();
    let reads = 0;
    const { calls } = serveTopics((call) =>
      isMessagesRead(call, 'default') && ++reads === 2 ? first.promise : undefined,
    );
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));

    let older!: Promise<boolean>;
    act(() => {
      older = view.result.current.session.refreshCanonicalHistory();
    });
    await act(async () => view.result.current.session.refreshCanonicalHistory());
    expect(calls.filter((call) => isMessagesRead(call, 'default'))[1].signal?.aborted).toBe(true);
    await act(async () => {
      first.resolve(jsonResponse({ detail: 'Old history read failed.' }, 500));
      await older;
    });

    expect(view.setError).not.toHaveBeenCalledWith('Old history read failed.');
  });
});

describe('useTopicSession saved continuations', () => {
  const isPathPut = (call: FetchCall) => call.method === 'PUT' && call.path.endsWith('/path');

  async function versionedSession(route: Route) {
    const served = serveTopics(route, true);
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.versioning?.active_path_id).toBe(pathA));
    return { ...view, ...served };
  }

  test('selects a saved continuation at the current revision and adopts the returned history', async () => {
    const view = await versionedSession((call) =>
      isPathPut(call) ? jsonResponse(versionedHistory(pathB, 'b'.repeat(64))) : undefined,
    );

    let selected: boolean | undefined;
    await act(async () => {
      selected = await view.result.current.session.selectCanonicalPath(pathB);
    });

    expect(selected).toBe(true);
    expect(view.calls.find(isPathPut)).toMatchObject({
      path: '/topics/topic-a/conversations/default/path',
      body: { path_id: pathB, session_revision: 'a'.repeat(64) },
    });
    expect(view.result.current.session.messages[1]).toMatchObject({ content: 'Answer B' });
    expect(view.result.current.session.versioning).toMatchObject({
      active_path_id: pathB,
      session_revision: 'b'.repeat(64),
    });
    expect(view.ledger).toEqual({ begun: ['selectPath'], ends: 1 });
  });

  test('re-selecting the active continuation or selecting while busy sends nothing', async () => {
    const view = await versionedSession(() => undefined);

    await act(async () => {
      expect(await view.result.current.session.selectCanonicalPath(pathA)).toBe(false);
    });
    act(() => {
      view.result.current.activity.begin('send');
    });
    await act(async () => {
      expect(await view.result.current.session.selectCanonicalPath(pathB)).toBe(false);
    });

    expect(view.calls.some(isPathPut)).toBe(false);
    expect(view.ledger.begun).toEqual(['send']);
  });

  test('a refused selection reports the conflict and reloads canonical history', async () => {
    const view = await versionedSession((call) =>
      isPathPut(call) ? jsonResponse({ detail: 'The conversation changed. Reload.' }, 409) : undefined,
    );
    const historyReads = view.calls.filter((call) => isMessagesRead(call, 'default')).length;

    await act(async () => {
      expect(await view.result.current.session.selectCanonicalPath(pathB)).toBe(false);
    });

    expect(view.setError).toHaveBeenCalledWith('The conversation changed. Reload.');
    expect(view.calls.filter((call) => isMessagesRead(call, 'default'))).toHaveLength(historyReads + 1);
    expect(view.result.current.session.versioning?.active_path_id).toBe(pathA);
    expect(view.ledger).toEqual({ begun: ['selectPath'], ends: 1 });
  });

  test('a conversation switch during selection aborts it and ignores its late response', async () => {
    const response = deferred<Response>();
    const view = await versionedSession((call) => (isPathPut(call) ? response.promise : undefined));

    let selecting!: Promise<boolean>;
    act(() => {
      selecting = view.result.current.session.selectCanonicalPath(pathB);
    });
    await waitFor(() => expect(view.calls.some(isPathPut)).toBe(true));
    act(() => view.result.current.session.selectConversation('chat-2'));
    expect(view.calls.find(isPathPut)?.signal?.aborted).toBe(true);
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    await act(async () => {
      response.resolve(jsonResponse(versionedHistory(pathB, 'b'.repeat(64))));
      expect(await selecting).toBe(false);
    });

    expect(view.result.current.session.versioning?.active_path_id).toBe(pathA);
    expect(view.result.current.session.messages[1]).toMatchObject({ content: 'Answer A' });
    expect(view.ledger.ends).toBe(1);
  });
});

describe('useTopicSession learning goal', () => {
  const isGoalPut = (call: FetchCall) => call.method === 'PUT' && call.path.endsWith('/learning-goal');

  test('saves the edited goal for the topic', async () => {
    const { calls } = serveTopics();
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    act(() => view.result.current.session.setGoalDraft('Understand the proofs'));

    await act(async () => view.result.current.session.saveLearningGoal(submitEvent()));

    expect(calls.find(isGoalPut)).toMatchObject({
      path: '/topics/topic-a/learning-goal',
      body: { learning_goal: 'Understand the proofs' },
    });
    expect(view.result.current.session).toMatchObject({
      learningGoal: 'Understand the proofs',
      goalDraft: 'Understand the proofs',
      goalNotice: 'Learning goal saved for this topic.',
    });
    expect(view.ledger).toEqual({ begun: ['saveGoal'], ends: 1 });
  });

  test('an unchanged goal is not saved', async () => {
    const { calls } = serveTopics();
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));

    await act(async () => view.result.current.session.saveLearningGoal(submitEvent()));

    expect(calls.some(isGoalPut)).toBe(false);
    expect(view.ledger.begun).toEqual([]);
  });

  test('a failed save keeps the draft, reports the error and releases the activity', async () => {
    serveTopics((call) => (isGoalPut(call) ? jsonResponse({ detail: 'Goal is too long.' }, 400) : undefined));
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    act(() => view.result.current.session.setGoalDraft('A new goal'));

    await act(async () => view.result.current.session.saveLearningGoal(submitEvent()));

    expect(view.setError).toHaveBeenLastCalledWith('Goal is too long.');
    expect(view.result.current.session).toMatchObject({ learningGoal: 'Goal for topic-a', goalDraft: 'A new goal' });
    expect(view.ledger.ends).toBe(1);
  });

  test('a save that completes after a topic switch does not change the new topic', async () => {
    const response = deferred<Response>();
    serveTopics((call) => (isGoalPut(call) ? response.promise : undefined));
    const view = renderSession();
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    act(() => view.result.current.session.setGoalDraft('Goal typed in A'));
    let saving!: Promise<void>;
    act(() => {
      saving = view.result.current.session.saveLearningGoal(submitEvent());
    });

    view.rerender({ topic: 'topic-b' });
    await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
    await act(async () => {
      response.resolve(jsonResponse({ learning_goal: 'Goal typed in A' }));
      await saving;
    });

    expect(view.result.current.session).toMatchObject({ learningGoal: 'Goal for topic-b', goalNotice: '' });
    expect(view.ledger.ends).toBe(1);
  });
});
