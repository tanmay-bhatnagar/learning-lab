import { act, renderHook, waitFor } from '@testing-library/react';
import { useReducer } from 'react';
import { describe, expect, test, vi } from 'vitest';
import type { LabFile, Message, Model } from '../src/api/types';
import { useChat } from '../src/hooks/useChat';
import type { TopicSession } from '../src/hooks/useTopicSession';
import { emptyTopicSession, topicSessionReducer, type MessageVersioning } from '../src/state/topicSession';
import {
  activityLedger,
  doneEvent,
  jsonResponse,
  labFile,
  ndjsonResponse,
  pendingUntilAborted,
  stubFetch,
  submitEvent,
  testModel,
  testSettings,
  useLedgerActivity,
} from './hookHarness';

const history: Message[] = [
  { role: 'user', content: 'Earlier question' },
  { role: 'assistant', content: 'Earlier answer' },
];
const versioning: NonNullable<MessageVersioning> = {
  session_revision: 'a'.repeat(64),
  active_path_id: '11111111-1111-4111-8111-111111111111',
  paths: [{ id: '11111111-1111-4111-8111-111111111111', message_ids: [] }],
  versions: [],
};
const indexed = labFile('file-indexed');
const unindexed = labFile('file-markdown', { parser: 'markitdown', index_status: 'not_indexed' });

type ChatProps = {
  topic: string;
  conversation: string;
  selected: string[];
  files: LabFile[];
  versioning: MessageVersioning;
  topicReady: boolean;
  models: Model[];
};

function renderChat(overrides: Partial<ChatProps> = {}, input = 'Explain the method') {
  const ledger = activityLedger();
  const setError = vi.fn();
  const onTurnStart = vi.fn();
  const refreshCanonicalHistory = vi.fn(async () => true);
  const initialState = { ...emptyTopicSession(), topicReady: true, input, messages: history };
  const view = renderHook(
    (props: ChatProps) => {
      const activity = useLedgerActivity(ledger);
      const [state, dispatch] = useReducer(topicSessionReducer, initialState);
      const session = {
        ...state,
        files: props.files,
        selected: props.selected,
        versioning: props.versioning,
        dispatch,
        refreshCanonicalHistory,
      } as unknown as TopicSession;
      const chat = useChat(
        props.topic,
        props.conversation,
        testSettings,
        props.models,
        {},
        props.selected,
        props.topicReady,
        session,
        setError,
        activity,
        onTurnStart,
      );
      return { chat, state, activity: activity.activity, dispatch };
    },
    { initialProps: chatProps(overrides) },
  );
  return { ...view, ledger, setError, onTurnStart, refreshCanonicalHistory };
}

const lastMessage = (messages: Message[]) => messages[messages.length - 1];

describe('useChat request lifecycle', () => {
  test('sends the documented chat body to the active conversation and streams the answer into the new turn', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const chat = renderChat({ conversation: 'chat-2', selected: ['file-indexed'], files: [indexed] });

    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toMatchObject({ path: '/topics/topic-a/conversations/chat-2/chat', method: 'POST' });
    expect(calls[0].body).toEqual({
      message: 'Explain the method',
      file_ids: ['file-indexed'],
      model: 'model-a',
      think: false,
      context_limit: 4096,
    });
    expect(chat.result.current.state.input).toBe('');
    expect(chat.result.current.activity).toBe('sending');
    expect(chat.onTurnStart).toHaveBeenCalledOnce();

    await act(async () => {
      stream.send({ type: 'thinking', text: 'Plan' });
      stream.send({ type: 'token', text: 'Hello ' });
      stream.send({ type: 'token', text: 'there' });
      stream.send(doneEvent());
      stream.close();
      await sending;
    });

    const messages = chat.result.current.state.messages;
    expect(messages.slice(0, 3)).toEqual([...history, { role: 'user', content: 'Explain the method' }]);
    expect(lastMessage(messages)).toMatchObject({
      role: 'assistant',
      content: 'Hello there',
      thinking: 'Plan',
      model: 'model-a',
    });
    expect(lastMessage(messages).incomplete).toBeUndefined();
    expect(chat.result.current.state.context).toEqual({ used: 21, limit: 4096 });
    expect(chat.setError.mock.calls).toEqual([['']]);
    expect(chat.ledger).toEqual({ begun: ['send'], ends: 1 });
    expect(chat.result.current.activity).toBe('idle');
    expect(chat.refreshCanonicalHistory).not.toHaveBeenCalled();
  });

  test.each([
    [
      'an HTTP 422 preflight refusal',
      () => jsonResponse({ detail: 'Prompt does not fit.' }, 422),
      'Prompt does not fit.',
    ],
    ['an HTTP 409 conflict', () => jsonResponse({ detail: 'Topic is busy.' }, 409), 'Topic is busy.'],
    [
      'a network failure',
      () => Promise.reject(new TypeError('Failed to fetch')) as Promise<Response>,
      'Failed to fetch',
    ],
  ])('%s before acceptance restores the draft and removes the optimistic turn', async (_case, respond, message) => {
    stubFetch(respond);
    const chat = renderChat();

    await act(async () => chat.result.current.chat.send(submitEvent()));

    expect(chat.result.current.state.messages).toEqual(history);
    expect(chat.result.current.state.input).toBe('Explain the method');
    expect(chat.setError).toHaveBeenLastCalledWith(message);
    expect(chat.ledger).toEqual({ begun: ['send'], ends: 1 });
  });

  test.each([
    ['an error event', { type: 'error', message: 'The model stopped.' }, 'The model stopped.'],
    ['an early end of stream', null, 'Connection ended before the response completed.'],
  ])('%s after acceptance keeps partial text and marks the answer incomplete', async (_case, terminal, message) => {
    const stream = ndjsonResponse();
    stubFetch(() => stream.response);
    const chat = renderChat();

    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await act(async () => {
      stream.send({ type: 'token', text: 'Partial' });
      if (terminal) stream.send(terminal);
      stream.close();
      await sending;
    });

    const messages = chat.result.current.state.messages;
    expect(messages).toHaveLength(4);
    expect(messages[2]).toEqual({ role: 'user', content: 'Explain the method' });
    expect(lastMessage(messages)).toMatchObject({ role: 'assistant', content: 'Partial', incomplete: true });
    expect(chat.result.current.state.input).toBe('');
    expect(chat.setError).toHaveBeenLastCalledWith(message);
    expect(chat.ledger).toEqual({ begun: ['send'], ends: 1 });
  });

  test('Stop before response headers keeps the admitted turn and says the saved history is uncertain', async () => {
    const { calls } = stubFetch((call) => pendingUntilAborted(call.signal));
    const chat = renderChat();

    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    let endsWhenStopSettled = -1;
    await act(async () => {
      await chat.result.current.chat.stop();
      endsWhenStopSettled = chat.ledger.ends;
    });
    await act(async () => sending);

    expect(calls[0].signal?.aborted).toBe(true);
    expect(endsWhenStopSettled).toBe(1);
    expect(chat.setError).toHaveBeenLastCalledWith(
      'Response stopped before confirmation. Your message may have been saved; reload history to check.',
    );
    const messages = chat.result.current.state.messages;
    expect(messages[2]).toEqual({ role: 'user', content: 'Explain the method' });
    expect(lastMessage(messages)).toMatchObject({ role: 'assistant', content: '', incomplete: true });
    expect(chat.result.current.state.input).toBe('');
    expect(chat.ledger.ends).toBe(1);
  });

  test('Stop after acceptance aborts the stream, keeps partial text and waits for canonical reconciliation', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch((call) => {
      call.signal?.addEventListener('abort', () => stream.fail(new DOMException('Aborted', 'AbortError')));
      return stream.response;
    });
    const chat = renderChat({ versioning });

    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await act(async () => stream.send({ type: 'token', text: 'Partial' }));
    await waitFor(() => expect(lastMessage(chat.result.current.state.messages).content).toBe('Partial'));

    let refreshesWhenStopSettled = -1;
    await act(async () => {
      await chat.result.current.chat.stop();
      refreshesWhenStopSettled = chat.refreshCanonicalHistory.mock.calls.length;
    });
    await act(async () => sending);

    expect(calls[0].signal?.aborted).toBe(true);
    expect(calls[0].body).toMatchObject({
      path_id: versioning.active_path_id,
      session_revision: versioning.session_revision,
    });
    expect(refreshesWhenStopSettled).toBe(1);
    expect(chat.setError).toHaveBeenLastCalledWith(
      'Response stopped. Partial text is shown below; reload history to confirm what was saved.',
    );
    expect(lastMessage(chat.result.current.state.messages)).toMatchObject({ content: 'Partial', incomplete: true });
    expect(chat.ledger).toEqual({ begun: ['send'], ends: 1 });
  });

  test('stop with no request in flight resolves immediately', async () => {
    const chat = renderChat();
    await expect(chat.result.current.chat.stop()).resolves.toBeUndefined();
    expect(chat.ledger.ends).toBe(0);
  });

  test('a versioned send refreshes canonical history once after completion and after a refusal', async () => {
    let status = 200;
    stubFetch(() => {
      if (status !== 200) return jsonResponse({ detail: 'Selected path changed.' }, status);
      const stream = ndjsonResponse();
      stream.send({ type: 'token', text: 'Answer' });
      stream.send(doneEvent());
      stream.close();
      return stream.response;
    });
    const chat = renderChat({ versioning });

    await act(async () => chat.result.current.chat.send(submitEvent()));
    expect(chat.refreshCanonicalHistory).toHaveBeenCalledTimes(1);

    status = 409;
    act(() => chat.result.current.dispatch({ type: 'inputChanged', value: 'Second question' }));
    await act(async () => chat.result.current.chat.send(submitEvent()));
    expect(chat.refreshCanonicalHistory).toHaveBeenCalledTimes(2);
    expect(chat.result.current.state.input).toBe('Second question');
    expect(chat.ledger).toEqual({ begun: ['send', 'send'], ends: 2 });
  });

  test.each<[string, Partial<ChatProps>, string]>([
    ['blank input', {}, '   '],
    ['no installed active model', { models: [] }, 'Question'],
    ['no topic', { topic: '' }, 'Question'],
    ['a topic that is still loading', { topicReady: false }, 'Question'],
  ])('%s does not start a request or an activity', async (_case, overrides, input) => {
    const { mock } = stubFetch(() => jsonResponse({}));
    const chat = renderChat(overrides, input);

    await act(async () => chat.result.current.chat.send(submitEvent()));

    expect(mock).not.toHaveBeenCalled();
    expect(chat.ledger).toEqual({ begun: [], ends: 0 });
    expect(chat.onTurnStart).not.toHaveBeenCalled();
    expect(chat.result.current.state.messages).toEqual(history);
    expect(chat.result.current.state.input).toBe(input);
  });

  test('a busy shared activity blocks sending without touching the draft', async () => {
    const { mock } = stubFetch(() => jsonResponse({}));
    const ledger = activityLedger();
    const { result } = renderHook(() => {
      const activity = useLedgerActivity(ledger);
      const [state, dispatch] = useReducer(topicSessionReducer, {
        ...emptyTopicSession(),
        topicReady: true,
        input: 'Question',
      });
      const session = { ...state, dispatch, refreshCanonicalHistory: vi.fn() } as unknown as TopicSession;
      return {
        activity,
        state,
        chat: useChat(
          'topic-a',
          'default',
          testSettings,
          [testModel],
          {},
          [],
          true,
          session,
          vi.fn(),
          activity,
          vi.fn(),
        ),
      };
    });
    act(() => {
      result.current.activity.begin('upload');
    });

    await act(async () => result.current.chat.send(submitEvent()));

    expect(mock).not.toHaveBeenCalled();
    expect(result.current.state.input).toBe('Question');
    expect(ledger.begun).toEqual(['upload']);
  });
});

describe('useChat scope changes', () => {
  test.each<[string, Partial<ChatProps>]>([
    ['conversation', { conversation: 'chat-2' }],
    ['topic', { topic: 'topic-b' }],
  ])('a %s switch aborts the request and ignores events the old stream still delivers', async (_case, next) => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const chat = renderChat({ versioning });

    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await act(async () => stream.send({ type: 'token', text: 'Old answer' }));
    await waitFor(() => expect(lastMessage(chat.result.current.state.messages).content).toBe('Old answer'));
    const errorsBeforeSwitch = chat.setError.mock.calls.length;

    chat.rerender(chatProps({ versioning, ...next }));
    expect(calls[0].signal?.aborted).toBe(true);
    await act(async () => {
      stream.send({ type: 'token', text: ' late text' });
      stream.send(doneEvent('model-late', 999));
      stream.close();
      await sending;
    });

    const messages = chat.result.current.state.messages;
    expect(lastMessage(messages).content).toBe('Old answer');
    expect(lastMessage(messages).model).toBeUndefined();
    expect(chat.result.current.state.context).toEqual({});
    expect(chat.setError.mock.calls.length).toBe(errorsBeforeSwitch);
    expect(chat.refreshCanonicalHistory).not.toHaveBeenCalled();
    expect(chat.ledger).toEqual({ begun: ['send'], ends: 1 });
  });

  test('a failure that arrives after a scope switch is not reported in the new conversation', async () => {
    const { calls } = stubFetch((call) => pendingUntilAborted(call.signal));
    const chat = renderChat();
    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    chat.rerender(chatProps({ conversation: 'chat-2' }));
    await act(async () => sending);

    expect(chat.setError.mock.calls).toEqual([['']]);
    expect(chat.result.current.state.input).toBe('');
    expect(chat.ledger.ends).toBe(1);
  });

  test('unmount aborts the request and still releases the activity once', async () => {
    const { calls } = stubFetch((call) => pendingUntilAborted(call.signal));
    const chat = renderChat();
    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await waitFor(() => expect(calls).toHaveLength(1));

    chat.unmount();
    await sending;

    expect(calls[0].signal?.aborted).toBe(true);
    expect(chat.ledger.ends).toBe(1);
    expect(chat.refreshCanonicalHistory).not.toHaveBeenCalled();
  });
});

describe('useChat extra document search', () => {
  const eligible = { selected: ['file-indexed'], files: [indexed, unindexed] };

  test('is available only for a selected ready indexed file', () => {
    const chat = renderChat({ selected: ['file-markdown'], files: [indexed, unindexed] });
    expect(chat.result.current.chat.extraSearchAvailable).toBe(false);
    act(() => chat.result.current.chat.setExtraSearchEnabled(true));
    expect(chat.result.current.chat.extraSearch).toBe(false);

    chat.rerender(chatProps(eligible));
    expect(chat.result.current.chat.extraSearchAvailable).toBe(true);
    act(() => chat.result.current.chat.setExtraSearchEnabled(true));
    expect(chat.result.current.chat.extraSearch).toBe(true);
  });

  test('is sent explicitly, then resets once the server accepts the turn', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const chat = renderChat(eligible);
    act(() => chat.result.current.chat.setExtraSearchEnabled(true));

    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await waitFor(() => expect(chat.result.current.chat.extraSearch).toBe(false));
    expect(calls[0].body).toMatchObject({ extra_search: true, file_ids: ['file-indexed'] });
    await act(async () => {
      stream.send(doneEvent());
      stream.close();
      await sending;
    });
    expect(chat.result.current.chat.extraSearch).toBe(false);
  });

  test('survives a refusal before acceptance so the user can retry the same request', async () => {
    stubFetch(() => jsonResponse({ detail: 'Prompt does not fit.' }, 422));
    const chat = renderChat(eligible);
    act(() => chat.result.current.chat.setExtraSearchEnabled(true));

    await act(async () => chat.result.current.chat.send(submitEvent()));

    expect(chat.result.current.chat.extraSearch).toBe(true);
  });

  test.each<[string, Partial<ChatProps>]>([
    ['conversation', { conversation: 'chat-2' }],
    ['topic', { topic: 'topic-b' }],
    ['selection', { selected: ['file-markdown'] }],
  ])('resets on a %s change and does not return when the change is undone', (_case, change) => {
    const chat = renderChat(eligible);
    act(() => chat.result.current.chat.setExtraSearchEnabled(true));
    const base = chatProps(eligible);

    chat.rerender({ ...base, ...change });
    expect(chat.result.current.chat.extraSearch).toBe(false);
    chat.rerender(base);
    expect(chat.result.current.chat.extraSearch).toBe(false);
  });

  test.each([
    ['completion', (stream: ReturnType<typeof ndjsonResponse>) => stream.send(doneEvent())],
    ['an error event', (stream: ReturnType<typeof ndjsonResponse>) => stream.send({ type: 'error', message: 'x' })],
  ])('clears search progress after %s', async (_case, finish) => {
    const stream = ndjsonResponse();
    stubFetch(() => stream.response);
    const chat = renderChat(eligible);
    act(() => chat.result.current.chat.setExtraSearchEnabled(true));
    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await act(async () => stream.send({ type: 'evidence_status', stage: 'searching', warning: 'Few matches.' }));
    await waitFor(() =>
      expect(chat.result.current.chat.searchProgress).toEqual({ stage: 'searching', warning: 'Few matches.' }),
    );

    await act(async () => {
      finish(stream);
      stream.close();
      await sending;
    });

    expect(chat.result.current.chat.searchProgress).toBeNull();
  });

  test('clears search progress after Stop', async () => {
    const stream = ndjsonResponse();
    stubFetch((call) => {
      call.signal?.addEventListener('abort', () => stream.fail(new DOMException('Aborted', 'AbortError')));
      return stream.response;
    });
    const chat = renderChat(eligible);
    let sending!: Promise<void>;
    act(() => {
      sending = chat.result.current.chat.send(submitEvent());
    });
    await act(async () => stream.send({ type: 'evidence_status', stage: 'deciding' }));
    await waitFor(() => expect(chat.result.current.chat.searchProgress).toEqual({ stage: 'deciding' }));

    await act(async () => {
      await chat.result.current.chat.stop();
      await sending;
    });
    expect(chat.result.current.chat.searchProgress).toBeNull();
  });
});

function chatProps(overrides: Partial<ChatProps> = {}): ChatProps {
  return {
    topic: 'topic-a',
    conversation: 'default',
    selected: [],
    files: [],
    versioning: null,
    topicReady: true,
    models: [testModel],
    ...overrides,
  };
}
