import { describe, expect, test } from 'vitest';
import type { ChatOperation, Message } from '../src/api/types';
import {
  completedTopicProgressMessageCount,
  defaultTopicProgressMessageRange,
  topicProgressRangeIsComplete,
} from '../src/state/topicProgress';

const question = (content: string, status?: ChatOperation['status']): Message => ({
  role: 'user',
  content,
  ...(status
    ? {
        chat_operation: {
          schema_version: 1,
          operation_id: '11111111-1111-4111-8111-111111111111',
          turn_id: '22222222-2222-4222-8222-222222222222',
          status,
        },
      }
    : {}),
});
const answer = (content: string, incomplete = false): Message => ({
  role: 'assistant',
  content,
  ...(incomplete ? { incomplete: true } : {}),
});
const turns = (count: number): Message[] =>
  Array.from({ length: count }, (_, index) => [question(`Q${index}`), answer(`A${index}`)]).flat();

describe('topic progress source ranges', () => {
  test('completed message count drops trailing interrupted turns but keeps a finished history', () => {
    expect(completedTopicProgressMessageCount([])).toBe(0);
    expect(completedTopicProgressMessageCount(turns(2))).toBe(4);
    expect(completedTopicProgressMessageCount([...turns(1), question('Q'), answer('Partial', true)])).toBe(2);
    expect(completedTopicProgressMessageCount([...turns(1), question('Pending', 'running')])).toBe(2);
    expect(
      completedTopicProgressMessageCount([
        ...turns(1),
        question('Lost', 'interrupted'),
        question('Q', 'incomplete'),
        answer('Partial', true),
      ]),
    ).toBe(2);
    expect(completedTopicProgressMessageCount([...turns(1), question('Saved', 'completed'), answer('A')])).toBe(4);
  });

  test('default range ends before an unfinished operation and resumes after it', () => {
    const messages = [...turns(1), question('Lost', 'interrupted'), question('Later'), answer('Later answer')];
    expect(defaultTopicProgressMessageRange(messages)).toEqual({ startIndex: 3, endIndex: 5 });
    expect(defaultTopicProgressMessageRange([...turns(2), question('Pending', 'running')])).toEqual({
      startIndex: 0,
      endIndex: 4,
    });
  });

  test('default range falls back to the last complete segment when the newest one is interrupted', () => {
    const messages = [...turns(2), question('Q'), answer('Partial', true), question('Pending', 'running')];
    expect(defaultTopicProgressMessageRange(messages)).toEqual({ startIndex: 0, endIndex: 4 });
  });

  test('default range keeps the newest messages within the limit and ignores invalid limits', () => {
    expect(defaultTopicProgressMessageRange(turns(10))).toEqual({ startIndex: 8, endIndex: 20 });
    expect(defaultTopicProgressMessageRange(turns(10), 4)).toEqual({ startIndex: 16, endIndex: 20 });
    for (const limit of [0, -2, 2.5, Number.NaN]) {
      expect(defaultTopicProgressMessageRange(turns(10), limit)).toEqual({ startIndex: 8, endIndex: 20 });
    }
  });

  test('default range is empty when nothing complete exists', () => {
    expect(defaultTopicProgressMessageRange([])).toEqual({ startIndex: 0, endIndex: 0 });
    expect(defaultTopicProgressMessageRange([question('Q'), answer('Partial', true)])).toEqual({
      startIndex: 0,
      endIndex: 0,
    });
    expect(defaultTopicProgressMessageRange([question('Pending', 'running')])).toEqual({ startIndex: 0, endIndex: 0 });
  });

  test('a chosen range is complete only when it avoids interrupted and trailing unfinished messages', () => {
    const messages = [
      ...turns(1),
      question('Q', 'incomplete'),
      answer('Partial', true),
      ...turns(1),
      question('Pending', 'running'),
    ];
    expect(topicProgressRangeIsComplete(messages, 0, 2)).toBe(true);
    expect(topicProgressRangeIsComplete(messages, 4, 6)).toBe(true);
    expect(topicProgressRangeIsComplete(messages, 0, 6)).toBe(false);
    expect(topicProgressRangeIsComplete(messages, 2, 3)).toBe(false);
    expect(topicProgressRangeIsComplete(messages, 4, 7)).toBe(false);
    expect(topicProgressRangeIsComplete([question('Q'), answer('Partial', true), ...turns(1)], 0, 1)).toBe(false);
  });

  test('a chosen range must be a non-empty integer slice inside the history', () => {
    const messages = turns(2);
    expect(topicProgressRangeIsComplete(messages, 0, 4)).toBe(true);
    for (const [start, end] of [
      [-1, 2],
      [2, 2],
      [3, 2],
      [0.5, 2],
      [0, 2.5],
      [0, 5],
    ]) {
      expect(topicProgressRangeIsComplete(messages, start, end)).toBe(false);
    }
  });
});
