import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, test } from 'vitest';
import { App } from '../src/App';
import { installFakeApi } from './fakeApi';

beforeEach(() => {
  window.localStorage.clear();
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 900, writable: true });
});

async function renderReady() {
  const user = userEvent.setup();
  render(<App />);
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled());
  return user;
}

const goalField = () => screen.getByRole('textbox', { name: /Your learning goal for this topic/ });
const chatRoute = { method: 'POST', path: /\/chat$/ };

describe('sending from the App', () => {
  test('Enter sends the draft once, Shift+Enter keeps writing, and the reply unlocks the composer', async () => {
    const fake = installFakeApi();
    const user = await renderReady();
    const message = screen.getByRole('textbox', { name: 'Message' });

    await user.type(message, 'First line{Shift>}{Enter}{/Shift}second line');
    expect(message).toHaveValue('First line\nsecond line');
    expect(fake.requestsTo(chatRoute)).toHaveLength(0);
    await user.keyboard('{Enter}');

    expect(await screen.findByText(/Echo: First line/)).toBeInTheDocument();
    expect(fake.requestsTo(chatRoute)).toHaveLength(1);
    expect(fake.requestsTo(chatRoute)[0].body).toMatchObject({ message: 'First line\nsecond line' });
    expect(message).toHaveValue('');
    await waitFor(() => expect(message).toBeEnabled());
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled();
  });

  test('a blank draft cannot be sent with Enter', async () => {
    const fake = installFakeApi();
    const user = await renderReady();

    await user.type(screen.getByRole('textbox', { name: 'Message' }), '   {Enter}');

    expect(fake.requestsTo(chatRoute)).toHaveLength(0);
    expect(screen.getByRole('button', { name: 'Send message' })).toBeDisabled();
  });

  test('a reply in progress locks other workspace actions until it finishes', async () => {
    const fake = installFakeApi();
    const user = await renderReady();
    fake.pauseNextChatStream();
    await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Hold on{Enter}');
    await screen.findByRole('button', { name: 'Stop response' });

    const locked = [
      screen.getByRole('button', { name: 'Topic B' }),
      screen.getByRole('button', { name: 'Create topic' }),
      screen.getByRole('button', { name: 'New topic' }),
      screen.getByRole('button', { name: 'Add PDF' }),
      screen.getByRole('button', { name: 'Current model: Qwen 3.5 · 9B' }),
      screen.getByRole('checkbox', { name: /Thinking/ }),
      screen.getByRole('textbox', { name: 'Message' }),
      goalField(),
    ];
    locked.forEach((control) => expect(control).toBeDisabled());

    fake.releaseChatStream();
    expect(await screen.findByText(/Echo: Hold on/)).toBeInTheDocument();
    await waitFor(() => locked.forEach((control) => expect(control).toBeEnabled()));
  });
});

describe('learning goal', () => {
  test('saves only a changed goal, shows progress, and confirms the save', async () => {
    const fake = installFakeApi();
    const user = await renderReady();
    expect(screen.getByRole('button', { name: 'Save learning goal' })).toBeDisabled();

    await user.clear(goalField());
    await user.type(goalField(), 'Prove the main theorem');
    expect(screen.getByText(/22\/2000/)).toBeInTheDocument();
    fake.pauseNextGoalPut('topic-a');
    await user.click(screen.getByRole('button', { name: 'Save learning goal' }));

    expect(await screen.findByRole('button', { name: 'Saving…' })).toBeDisabled();
    expect(goalField()).toBeDisabled();
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeDisabled();
    fake.releaseGoalPut();

    expect(await screen.findByRole('status')).toHaveTextContent('Learning goal saved for this topic.');
    expect(fake.requestsTo({ method: 'PUT', path: '/topics/topic-a/learning-goal' })[0].body).toEqual({
      learning_goal: 'Prove the main theorem',
    });
    expect(screen.getByRole('button', { name: 'Save learning goal' })).toBeDisabled();
    expect(goalField()).toBeEnabled();
  });

  test('a rejected save keeps the draft, shows the server detail and can be dismissed', async () => {
    const fake = installFakeApi();
    const user = await renderReady();
    fake.failNext({ method: 'PUT', path: '/topics/topic-a/learning-goal' }, 422, 'Learning goal is too long.');

    await user.clear(goalField());
    await user.type(goalField(), 'Unsaved ambition');
    await user.click(screen.getByRole('button', { name: 'Save learning goal' }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Learning goal is too long.');
    expect(goalField()).toHaveValue('Unsaved ambition');
    expect(screen.getByRole('button', { name: 'Save learning goal' })).toBeEnabled();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();

    await user.click(within(alert).getByRole('button', { name: 'Dismiss error' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(goalField()).toHaveValue('Unsaved ambition');
  });
});
