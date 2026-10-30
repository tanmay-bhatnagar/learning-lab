import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';
import { useActivity } from '../src/hooks/useActivity';
import { useTopicSession } from '../src/hooks/useTopicSession';
import { installFakeApi } from './fakeApi';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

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
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useTopicSession('topic-a', vi.fn(), activity.activity, activity);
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
  const { result } = renderHook(() => {
    const activity = useActivity();
    return useTopicSession('topic-a', vi.fn(), activity.activity, activity);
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
