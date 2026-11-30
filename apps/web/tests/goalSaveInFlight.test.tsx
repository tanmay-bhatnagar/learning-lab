import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, test } from 'vitest';
import { App } from '../src/App';
import { installFakeApi } from './fakeApi';

beforeEach(() => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 900, writable: true });
});

describe('learning goal save in flight', () => {
  test('topic switching stays blocked until the save settles, then the goal belongs to its own topic', async () => {
    const fake = installFakeApi();
    const user = userEvent.setup();
    render(<App />);
    const goalField = await screen.findByPlaceholderText(/What would you like to learn/i);
    await waitFor(() => expect(goalField).toHaveValue('Learn A'));
    await waitFor(() => expect(goalField).not.toBeDisabled());

    fake.pauseNextGoalPut('topic-a');
    await user.clear(goalField);
    await user.type(goalField, 'Understand eigenvectors');
    await user.click(screen.getByRole('button', { name: 'Save learning goal' }));

    await waitFor(() => expect(screen.getByRole('button', { name: 'Saving…' })).toBeDisabled());
    expect(screen.getByRole('button', { name: 'Topic B' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Create topic' })).toBeDisabled();
    expect(goalField).toBeDisabled();

    act(() => fake.releaseGoalPut());
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Learning goal saved for this topic.'));
    expect(fake.topicGoals['topic-a']).toBe('Understand eigenvectors');
    expect(fake.topicGoals['topic-b']).toBe('Learn B');
    expect(screen.getByRole('button', { name: 'Topic B' })).not.toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Topic B' }));
    await waitFor(() => expect(screen.getByPlaceholderText(/What would you like to learn/i)).toHaveValue('Learn B'));
    expect(screen.queryByText('Learning goal saved for this topic.')).not.toBeInTheDocument();
  });
});
