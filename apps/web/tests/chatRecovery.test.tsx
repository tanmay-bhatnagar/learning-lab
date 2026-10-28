import { createRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { messageSchema, type Message } from '../src/api/types';
import { MessageList } from '../src/components/MessageList';
import { defaultTopicProgressMessageRange, topicProgressRangeIsComplete } from '../src/state/topicProgress';

const interrupted: Message = {
  role: 'user',
  content: 'What is a median?',
  chat_operation: {
    schema_version: 1,
    operation_id: 'bf0a07af-46b7-424a-9cb7-7b1feac48f0b',
    turn_id: '25334ce7-d5f6-4943-804a-ff51b07f337e',
    status: 'interrupted',
  },
};

afterEach(cleanup);

describe('saved chat recovery', () => {
  it('shows an interrupted question without inventing an assistant or retry action', () => {
    render(
      <MessageList
        messages={[interrupted]}
        models={[]}
        topic="synthetic"
        files={[]}
        sending={false}
        bottomRef={createRef<HTMLDivElement>()}
        onStarterPrompt={vi.fn()}
      />,
    );
    expect(screen.getByText('What is a median?')).toBeTruthy();
    expect(screen.getByText(/Interrupted.*No complete answer was saved/)).toBeTruthy();
    expect(screen.queryByText('Learning Lab')).toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('validates known operation metadata while continuing to accept legacy messages', () => {
    expect(messageSchema.safeParse(interrupted).success).toBe(true);
    expect(messageSchema.safeParse({ role: 'user', content: 'legacy' }).success).toBe(true);
    expect(messageSchema.safeParse({ ...interrupted, chat_operation: { status: 'made-up' } }).success).toBe(false);
  });

  it('excludes a user-only interrupted operation from progress, retaining later completed ranges', () => {
    const messages: Message[] = [
      interrupted,
      { role: 'user', content: 'Explain means' },
      { role: 'assistant', content: 'A mean is the sum divided by count.' },
    ];
    expect(topicProgressRangeIsComplete(messages, 0, 1)).toBe(false);
    expect(topicProgressRangeIsComplete(messages, 1, 3)).toBe(true);
    expect(defaultTopicProgressMessageRange(messages)).toEqual({ startIndex: 1, endIndex: 3 });
    expect(defaultTopicProgressMessageRange([interrupted])).toEqual({ startIndex: 0, endIndex: 0 });
  });
});
