import { describe, expect, test } from 'vitest';
import type { Message } from '../src/api/types';
import { applyStreamEvent, failTurn, rejectTurn, startTurn } from '../src/state/chatStream';

const history: Message[] = [
  { role: 'user', content: 'Earlier question' },
  { role: 'assistant', content: 'Earlier answer', thinking: 'Earlier plan', model: 'old-model' },
];

describe('chatStream', () => {
  test('startTurn appends user and empty assistant placeholders', () => {
    expect(startTurn(history, 'Hello')).toEqual([
      ...history,
      { role: 'user', content: 'Hello' },
      { role: 'assistant', content: '', thinking: '' },
    ]);
  });

  test('applyStreamEvent folds thinking, token, model and retrieval onto the last message', () => {
    let messages = startTurn([], 'Hi');
    messages = applyStreamEvent(messages, { type: 'thinking', text: 'Plan' });
    messages = applyStreamEvent(messages, { type: 'token', text: 'Answer' });
    messages = applyStreamEvent(messages, {
      type: 'done',
      model: 'qwen3.5:9b',
      retrieval: { mode: 'none', citations: [] },
    });
    expect(messages.at(-1)).toMatchObject({
      thinking: 'Plan',
      content: 'Answer',
      model: 'qwen3.5:9b',
      retrieval: { mode: 'none', citations: [] },
    });
  });

  test('chunks concatenate in order, null text is ignored and earlier messages are never touched', () => {
    let messages = startTurn(history, 'Hi');
    for (const text of ['An', null, 'swer', undefined, ' ✓'])
      messages = applyStreamEvent(messages, { type: 'token', text });
    messages = applyStreamEvent(messages, { type: 'thinking', text: null });
    messages = applyStreamEvent(messages, { type: 'thinking', text: 'Plan' });
    expect(messages.slice(0, 3)).toEqual(startTurn(history, 'Hi').slice(0, 3));
    expect(messages[0]).toBe(history[0]);
    expect(messages[1]).toBe(history[1]);
    expect(messages.at(-1)).toEqual({ role: 'assistant', content: 'Answer ✓', thinking: 'Plan' });
  });

  test('thinking accumulates onto a message that started without a thinking field', () => {
    const messages = applyStreamEvent([{ role: 'assistant', content: '' }], { type: 'thinking', text: 'Plan' });
    expect(messages[0].thinking).toBe('Plan');
  });

  test('progress, error and empty done events leave the transcript unchanged', () => {
    const messages = startTurn(history, 'Hi');
    expect(applyStreamEvent(messages, { type: 'evidence_status', stage: 'searching', warning: 'w' })).toBe(messages);
    expect(applyStreamEvent(messages, { type: 'error', message: 'failed' })).toBe(messages);
    expect(applyStreamEvent(messages, { type: 'done', context: { used: 1 } })).toBe(messages);
    expect(applyStreamEvent(messages, { type: 'done', model: null, retrieval: null })).toBe(messages);
  });

  test('events without any message are ignored', () => {
    const empty: Message[] = [];
    expect(applyStreamEvent(empty, { type: 'token', text: 'orphan' })).toBe(empty);
  });

  test('failTurn marks only the last message incomplete and explains a user stop', () => {
    const messages = applyStreamEvent(startTurn(history, 'Hi'), { type: 'token', text: 'Partial' });
    const stopped = failTurn(messages, true);
    expect(stopped.messages.slice(0, -1)).toEqual(messages.slice(0, -1));
    expect(stopped.messages.at(-1)).toEqual({ ...messages.at(-1), incomplete: true });
    expect(stopped.error).toBe(
      'Response stopped. Partial text is shown below; reload history to confirm what was saved.',
    );
    expect(failTurn(messages, false).error).toBeUndefined();
    expect(failTurn([], true)).toEqual({ messages: [] });
  });

  test('rejectTurn removes exactly the unaccepted user and assistant pair', () => {
    expect(rejectTurn(startTurn(history, 'Hi'))).toEqual(history);
    const single: Message[] = [{ role: 'user', content: 'Only' }];
    expect(rejectTurn(single)).toBe(single);
  });
});
