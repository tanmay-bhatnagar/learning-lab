import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { App } from '../src/App';
import { installFakeApi, settle } from './fakeApi';

beforeEach(() => {
  window.localStorage.clear();
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 900, writable: true });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function renderReady() {
  const user = userEvent.setup();
  const view = render(<App />);
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled());
  return { user, view };
}

function topicDialog() {
  return screen.getByRole('dialog', { name: 'Make room for a new topic' });
}

describe('creating topics', () => {
  test('creates a trimmed topic, selects it and shows its empty conversation', async () => {
    const fake = installFakeApi();
    const { user } = await renderReady();

    await user.click(screen.getByRole('button', { name: 'New topic' }));
    const create = within(topicDialog()).getByRole('button', { name: 'Create topic' });
    expect(create).toBeDisabled();
    await user.type(within(topicDialog()).getByRole('textbox', { name: 'Topic name' }), '   ');
    expect(create).toBeDisabled();
    await user.type(within(topicDialog()).getByRole('textbox', { name: 'Topic name' }), 'Graph theory  ');
    await user.click(create);

    expect(await screen.findByRole('heading', { name: 'Graph theory', level: 1 })).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(fake.requestsTo({ method: 'POST', path: '/topics' })[0].body).toEqual({ name: 'Graph theory' });
    expect(await screen.findByRole('heading', { name: 'Follow your curiosity.' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Graph theory' })).toHaveClass('selected');
    expect(screen.getByRole('button', { name: 'Topic A' })).not.toHaveClass('selected');
  });

  test('keeps the dialog and typed name open with the server detail when creation fails', async () => {
    const fake = installFakeApi();
    const { user } = await renderReady();
    fake.failNext({ method: 'POST', path: '/topics' }, 409, 'A topic with this name already exists.');

    await user.click(screen.getByRole('button', { name: 'Create topic' }));
    await user.type(within(topicDialog()).getByRole('textbox', { name: 'Topic name' }), 'Topic A');
    await user.click(within(topicDialog()).getByRole('button', { name: 'Create topic' }));

    expect(await within(topicDialog()).findByRole('alert')).toHaveTextContent('A topic with this name already exists.');
    expect(within(topicDialog()).getByRole('textbox', { name: 'Topic name' })).toHaveValue('Topic A');
    expect(screen.getAllByRole('button', { name: 'Topic A' })).toHaveLength(1);
    expect(screen.getByRole('heading', { name: 'Topic A', level: 1 })).toBeInTheDocument();
  });

  test('blocks closing and resubmitting while the topic is being created', async () => {
    const fake = installFakeApi();
    const { user } = await renderReady();
    const held = fake.pauseNext({ method: 'POST', path: '/topics' });
    await user.click(screen.getByRole('button', { name: 'New topic' }));
    await user.type(within(topicDialog()).getByRole('textbox', { name: 'Topic name' }), 'Slow topic');
    await user.click(within(topicDialog()).getByRole('button', { name: 'Create topic' }));
    await held.reached;

    expect(within(topicDialog()).getByRole('button', { name: 'Close' })).toBeDisabled();
    expect(within(topicDialog()).getByRole('button', { name: 'Create topic' })).toBeDisabled();
    await user.type(within(topicDialog()).getByRole('textbox', { name: 'Topic name' }), '{Enter}');
    held.release();

    expect(await screen.findByRole('button', { name: 'Slow topic' })).toBeInTheDocument();
    expect(fake.topicPostCount).toBe(1);
  });

  test('closing the dialog discards the typed name', async () => {
    const fake = installFakeApi();
    const { user } = await renderReady();
    await user.click(screen.getByRole('button', { name: 'New topic' }));
    await user.type(within(topicDialog()).getByRole('textbox', { name: 'Topic name' }), 'Abandoned');

    await user.click(within(topicDialog()).getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'New topic' }));

    expect(within(topicDialog()).getByRole('textbox', { name: 'Topic name' })).toHaveValue('');
    expect(fake.topicPostCount).toBe(0);
  });

  test('an empty workspace offers topic creation and no topic-bound actions', async () => {
    installFakeApi({ topics: [] });
    const user = userEvent.setup();
    render(<App />);

    expect(await screen.findByText('Give your next question a home. Create a topic to begin.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Your next idea starts here' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add PDF' })).toBeDisabled();
    expect(screen.queryByRole('combobox', { name: 'Conversation' })).not.toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'Message' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Create your first topic' }));
    expect(topicDialog()).toBeInTheDocument();
  });
});

describe('switching topics', () => {
  test('a fast switch back cancels the abandoned topic load and shows only the final topic', async () => {
    const fake = installFakeApi({
      messages: {
        'topic-a': [{ role: 'user', content: 'Message A' }],
        'topic-b': [{ role: 'user', content: 'Message B' }],
      },
    });
    const { user } = await renderReady();
    const heldB = fake.pauseNext({ method: 'GET', path: '/topics/topic-b/conversations/default/messages' });

    await user.click(screen.getByRole('button', { name: 'Topic B' }));
    await heldB.reached;
    expect(screen.getByText('Loading topic…')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Topic A' }));
    expect(await screen.findByText('Message A')).toBeInTheDocument();
    heldB.release();
    await settle();

    expect(screen.getByText('Message A')).toBeInTheDocument();
    expect(screen.queryByText('Message B')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Topic A', level: 1 })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('a failed topic load is visible, keeps the topic unusable and recovers through Reload', async () => {
    const fake = installFakeApi();
    const { user } = await renderReady();
    fake.failNext({ method: 'GET', path: '/topics/topic-b/files' }, 500, 'Saved file records are corrupt.');

    await user.click(screen.getByRole('button', { name: 'Topic B' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Saved file records are corrupt.');
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add PDF' })).toBeDisabled();
    expect(screen.getByRole('combobox', { name: 'Conversation' })).toBeDisabled();

    await user.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Reload' }));

    expect(await screen.findByText('Hello from Topic B')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('switching topics clears an unsent composer draft and keeps each topic selection separate', async () => {
    installFakeApi();
    const { user } = await renderReady();
    await user.click(screen.getByRole('button', { name: /Attached files/ }));
    await user.click(screen.getByRole('checkbox', { name: 'Include paper-a.pdf in chat' }));
    await user.click(screen.getByRole('button', { name: 'Conversation' }));
    await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Unsent in A');

    await user.click(screen.getByRole('button', { name: 'Topic B' }));
    await screen.findByText('Hello from Topic B');
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('');
    expect(screen.queryByRole('button', { name: /documents? included/ })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Topic A' }));
    await screen.findByText('Hello from Topic A');
    expect(await screen.findByRole('button', { name: /1 document included/ })).toBeInTheDocument();
  });

  test('selecting a topic on a narrow screen closes the sidebar', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390, writable: true });
    installFakeApi();
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole('button', { name: 'Topic B' });
    await user.click(screen.getByRole('button', { name: 'Show sidebar' }));
    expect(screen.getByRole('button', { name: 'Hide sidebar' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Topic B' }));

    expect(document.querySelector('.app')).toHaveClass('collapsed');
    expect(screen.getByRole('button', { name: 'Show sidebar' })).toBeInTheDocument();
  });

  test('the top bar names the current page', async () => {
    installFakeApi();
    const { user } = await renderReady();
    const title = () => document.querySelector('.topbar strong');

    expect(title()).toHaveTextContent('Topic A');
    await user.click(screen.getByRole('button', { name: 'Settings' }));
    expect(title()).toHaveTextContent('Settings');
    await user.click(screen.getByRole('button', { name: 'My proficiency' }));
    expect(title()).toHaveTextContent('My proficiency');
    await user.click(screen.getByRole('button', { name: 'Conversations' }));
    expect(title()).toHaveTextContent('Topic A');
    await user.click(screen.getByRole('button', { name: 'Hide sidebar' }));
    expect(document.querySelector('.app')).toHaveClass('collapsed');
  });
});
