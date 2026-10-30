import { act, renderHook, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { expect, test, vi } from 'vitest';
import type { Model, Settings } from '../src/api/types';
import type { TopicSession } from '../src/hooks/useTopicSession';
import { useActivity } from '../src/hooks/useActivity';
import { useChat } from '../src/hooks/useChat';
import { installFakeApi } from './fakeApi';

test('sends the canonical path revision and refreshes history after an accepted normal chat turn', async () => {
  installFakeApi();
  const originalFetch = globalThis.fetch;
  const requestBodies: Record<string, unknown>[] = [];
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (url.endsWith('/topics/topic-a/conversations/default/chat')) {
      requestBodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
    }
    return originalFetch(input, init);
  });
  const refreshCanonicalHistory = vi.fn(async () => {});
  const session = {
    input: 'Add this to the conversation',
    files: [],
    selected: [],
    topicReady: true,
    dispatch: vi.fn(),
    refreshCanonicalHistory,
    versioning: {
      session_revision: 'a'.repeat(64),
      active_path_id: '11111111-1111-4111-8111-111111111111',
      paths: [{ id: '11111111-1111-4111-8111-111111111111', message_ids: [] }],
      versions: [],
    },
  } as unknown as TopicSession;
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
  const setError = vi.fn();

  const { result } = renderHook(
    () => {
      const activity = useActivity();
      return useChat('topic-a', 'default', settings, [model], {}, [], true, session, setError, activity, vi.fn());
    },
    { wrapper: StrictMode },
  );

  await act(async () => {
    await result.current.send({ preventDefault: vi.fn() } as unknown as React.FormEvent);
  });

  expect(requestBodies).toHaveLength(1);
  expect(requestBodies[0]).toMatchObject({
    path_id: '11111111-1111-4111-8111-111111111111',
    session_revision: 'a'.repeat(64),
  });
  expect(refreshCanonicalHistory).toHaveBeenCalledOnce();
});

test('a scope switch aborts normal chat without refreshing the previous conversation history', async () => {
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
  const session = {
    input: 'A question in the first conversation',
    files: [],
    selected: [],
    topicReady: true,
    dispatch: vi.fn(),
    refreshCanonicalHistory,
    versioning: {
      session_revision: 'a'.repeat(64),
      active_path_id: '11111111-1111-4111-8111-111111111111',
      paths: [{ id: '11111111-1111-4111-8111-111111111111', message_ids: [] }],
      versions: [],
    },
  } as unknown as TopicSession;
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
  const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
  const setError = vi.fn();
  const onTurnStart = vi.fn();
  const { result, rerender } = renderHook(
    ({ conversation }: { conversation: string }) =>
      useChat('topic-a', conversation, settings, [model], {}, [], true, session, setError, activityApi, onTurnStart),
    { initialProps: { conversation: 'default' } },
  );

  let sending!: Promise<void>;
  act(() => {
    sending = result.current.send({ preventDefault: vi.fn() } as unknown as React.FormEvent);
  });
  await waitFor(() => expect(requestSignal).toBeDefined());
  rerender({ conversation: 'conversation-b' });
  await act(async () => sending);

  expect(requestSignal?.aborted).toBe(true);
  expect(refreshCanonicalHistory).not.toHaveBeenCalled();
  expect(activityApi.end).toHaveBeenCalledOnce();
});
