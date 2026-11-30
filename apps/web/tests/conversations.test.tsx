import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { App } from '../src/App';
import { ConversationBar } from '../src/components/ConversationBar';
import { installFakeApi, readyFile, settle } from './fakeApi';

beforeEach(() => {
  localStorage.clear();
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 900, writable: true });
});

test('creates, renames and switches independent chats within one topic', async () => {
  installFakeApi();
  const user = userEvent.setup();
  render(<App />);
  expect(await screen.findByText('Hello from Topic A')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'New chat' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Paper questions');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.queryByText('Hello from Topic A')).not.toBeInTheDocument());
  expect(screen.getByRole('combobox', { name: 'Conversation' })).toHaveValue('chat-1');
  await user.click(screen.getByRole('button', { name: 'Rename' }));
  await user.clear(screen.getByRole('textbox', { name: 'Conversation title' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Deep dive');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  expect(await screen.findByRole('option', { name: 'Deep dive' })).toBeInTheDocument();
  await user.selectOptions(screen.getByRole('combobox', { name: 'Conversation' }), 'default');
  expect(await screen.findByText('Hello from Topic A')).toBeInTheDocument();
});

test('keeps an unsaved topic learning goal while switching conversations', async () => {
  installFakeApi();
  const user = userEvent.setup();
  render(<App />);
  const goal = await screen.findByLabelText(/Your learning goal for this topic/);
  await user.clear(goal);
  await user.type(goal, 'Explore the paper carefully');
  await user.click(screen.getByRole('button', { name: 'New chat' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Paper questions');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Conversation' })).toHaveValue('chat-1'));
  expect(await screen.findByLabelText(/Your learning goal for this topic/)).toHaveValue('Explore the paper carefully');
  await user.selectOptions(screen.getByRole('combobox', { name: 'Conversation' }), 'default');
  expect(await screen.findByLabelText(/Your learning goal for this topic/)).toHaveValue('Explore the paper carefully');
});

test('discards a rename draft when switching conversations', async () => {
  installFakeApi();
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText('Hello from Topic A');
  await user.click(screen.getByRole('button', { name: 'New chat' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Second chat');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Conversation' })).toHaveValue('chat-1'));
  await user.click(screen.getByRole('button', { name: 'Rename' }));
  await user.clear(screen.getByRole('textbox', { name: 'Conversation title' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Stale rename');
  await user.selectOptions(screen.getByRole('combobox', { name: 'Conversation' }), 'default');
  expect(screen.queryByRole('textbox', { name: 'Conversation title' })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Rename' }));
  expect(screen.getByRole('textbox', { name: 'Conversation title' })).toHaveValue('Main chat');
});

test('discards a conversation editor when switching topics', async () => {
  installFakeApi();
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText('Hello from Topic A');
  await user.click(screen.getByRole('button', { name: 'Rename' }));
  await user.clear(screen.getByRole('textbox', { name: 'Conversation title' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Topic A draft');
  await user.click(screen.getByRole('button', { name: 'Topic B' }));
  await screen.findByText('Hello from Topic B');
  expect(screen.queryByRole('textbox', { name: 'Conversation title' })).not.toBeInTheDocument();
});

test('a disabled conversation editor cannot submit create or rename', () => {
  const onCreate = vi.fn();
  const onRename = vi.fn();
  const props = {
    conversations: [{ id: 'default', title: 'Default' }],
    activeId: 'default',
    onSelect: vi.fn(),
    onCreate,
    onRename,
  };
  const { rerender } = render(<ConversationBar {...props} disabled={false} />);
  fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Conversation title' }), { target: { value: 'Draft' } });
  rerender(<ConversationBar {...props} disabled />);
  const form = screen.getByRole('textbox', { name: 'Conversation title' }).closest('form');
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  fireEvent.submit(form!);
  expect(onCreate).not.toHaveBeenCalled();
  expect(onRename).not.toHaveBeenCalled();

  rerender(<ConversationBar {...props} disabled={false} />);
  fireEvent.click(screen.getByRole('button', { name: 'Rename' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Conversation title' }), { target: { value: 'Renamed' } });
  rerender(<ConversationBar {...props} disabled />);
  fireEvent.submit(screen.getByRole('textbox', { name: 'Conversation title' }).closest('form')!);
  expect(onRename).not.toHaveBeenCalled();
});

test('the conversation editor trims titles, refuses blank titles and cancels without saving', async () => {
  const onCreate = vi.fn();
  const onRename = vi.fn();
  const user = userEvent.setup();
  render(
    <ConversationBar
      conversations={[{ id: 'default', title: 'Main chat' }]}
      activeId="default"
      disabled={false}
      onSelect={vi.fn()}
      onCreate={onCreate}
      onRename={onRename}
    />,
  );

  await user.click(screen.getByRole('button', { name: 'New chat' }));
  const title = screen.getByRole('textbox', { name: 'Conversation title' });
  expect(title).toHaveAttribute('maxlength', '100');
  await user.type(title, '   ');
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  await user.type(title, ' Paper notes ');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  expect(onCreate).toHaveBeenCalledWith('Paper notes');
  expect(screen.queryByRole('textbox', { name: 'Conversation title' })).not.toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: 'Rename' }));
  await user.clear(screen.getByRole('textbox', { name: 'Conversation title' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Never saved');
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(onRename).not.toHaveBeenCalled();
  expect(screen.getByRole('option', { name: 'Main chat' })).toBeInTheDocument();
});

test('a failed conversation create keeps the current chat and shows the server detail', async () => {
  const fake = installFakeApi();
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText('Hello from Topic A');
  fake.failNext(
    { method: 'POST', path: '/topics/topic-a/conversations' },
    500,
    'Could not save the conversation list.',
  );

  await user.click(screen.getByRole('button', { name: 'New chat' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Lost chat');
  await user.click(screen.getByRole('button', { name: 'Save' }));

  expect(await screen.findByRole('alert')).toHaveTextContent('Could not save the conversation list.');
  expect(screen.getByRole('combobox', { name: 'Conversation' })).toHaveValue('default');
  expect(screen.getAllByRole('option')).toHaveLength(1);
  expect(screen.getByText('Hello from Topic A')).toBeInTheDocument();
  expect(screen.getByRole('combobox', { name: 'Conversation' })).toBeEnabled();
});

test('a failed rename keeps the saved title and shows the server detail', async () => {
  const fake = installFakeApi();
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText('Hello from Topic A');
  fake.failNext({ method: 'PATCH', path: '/topics/topic-a/conversations/default' }, 400, 'Title is too long.');

  await user.click(screen.getByRole('button', { name: 'Rename' }));
  await user.clear(screen.getByRole('textbox', { name: 'Conversation title' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Rejected title');
  await user.click(screen.getByRole('button', { name: 'Save' }));

  expect(await screen.findByRole('alert')).toHaveTextContent('Title is too long.');
  expect(screen.getByRole('option', { name: 'Main chat' })).toBeInTheDocument();
  expect(screen.queryByRole('option', { name: 'Rejected title' })).not.toBeInTheDocument();
});

test('switching conversation during a reply stops it and its late events cannot reach the new chat', async () => {
  const fake = installFakeApi();
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText('Hello from Topic A');
  await user.click(screen.getByRole('button', { name: 'New chat' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Second');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Conversation' })).toHaveValue('chat-1'));
  await user.selectOptions(screen.getByRole('combobox', { name: 'Conversation' }), 'default');
  await screen.findByText('Hello from Topic A');

  fake.pauseNextChatStream();
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Question for main');
  await user.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByRole('button', { name: 'Stop response' })).toBeInTheDocument();

  await user.selectOptions(screen.getByRole('combobox', { name: 'Conversation' }), 'chat-1');
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Conversation' })).toHaveValue('chat-1'));
  fake.releaseChatStream();
  await settle();

  expect(screen.queryByText('Question for main')).not.toBeInTheDocument();
  expect(screen.queryByText(/Echo: Question for main/)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Send message' })).toBeInTheDocument();
  expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled();
});

test('a failed conversation history load makes the chat unusable until Reload succeeds', async () => {
  const fake = installFakeApi();
  const user = userEvent.setup();
  render(<App />);
  await screen.findByText('Hello from Topic A');
  await user.click(screen.getByRole('button', { name: 'New chat' }));
  await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Second');
  await user.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled());
  fake.failNext(
    { method: 'GET', path: '/topics/topic-a/conversations/default/messages' },
    500,
    'Saved chat could not be read.',
  );

  await user.selectOptions(screen.getByRole('combobox', { name: 'Conversation' }), 'default');

  expect(await screen.findByRole('alert')).toHaveTextContent('Saved chat could not be read.');
  expect(screen.getByRole('textbox', { name: 'Message' })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: 'Reload' }));
  expect(await screen.findByText('Hello from Topic A')).toBeInTheDocument();
  expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled();
});

describe('selected files per conversation', () => {
  const key = (conversation: string) => `learning-lab:selected:topic-a:${conversation}`;
  const twoFiles = { files: { 'topic-a': [readyFile('file-1', 'paper-a.pdf'), readyFile('file-2', 'paper-b.pdf')] } };

  test('remembers each conversation selection and restores it after a reload', async () => {
    installFakeApi(twoFiles);
    const user = userEvent.setup();
    const view = render(<App />);
    await screen.findByText('Hello from Topic A');
    await user.click(screen.getByRole('button', { name: /Attached files/ }));
    await user.click(screen.getByRole('checkbox', { name: 'Include paper-b.pdf in chat' }));
    expect(JSON.parse(localStorage.getItem(key('default'))!)).toEqual(['file-2']);

    await user.click(screen.getByRole('button', { name: 'New chat' }));
    await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Fresh');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Conversation' })).toHaveValue('chat-1'));
    await user.click(await screen.findByRole('button', { name: /Attached files/ }));
    expect(await screen.findByRole('checkbox', { name: 'Include paper-b.pdf in chat' })).not.toBeChecked();

    await user.selectOptions(screen.getByRole('combobox', { name: 'Conversation' }), 'default');
    await user.click(await screen.findByRole('button', { name: /Attached files/ }));
    expect(await screen.findByRole('checkbox', { name: 'Include paper-b.pdf in chat' })).toBeChecked();

    view.unmount();
    render(<App />);
    await screen.findByText('Hello from Topic A');
    await user.click(screen.getByRole('button', { name: /Attached files/ }));
    expect(screen.getByRole('checkbox', { name: 'Include paper-b.pdf in chat' })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Include paper-a.pdf in chat' })).not.toBeChecked();
  });

  test('drops remembered files that no longer exist', async () => {
    localStorage.setItem(key('default'), JSON.stringify(['file-1', 'deleted-file']));
    const fake = installFakeApi(twoFiles);
    render(<App />);
    expect(await screen.findByRole('button', { name: /1 document included/ })).toBeInTheDocument();

    await userEvent.setup().type(screen.getByRole('textbox', { name: 'Message' }), 'Use the paper{Enter}');
    await screen.findByText(/Echo: Use the paper/);
    expect(fake.requestsTo({ method: 'POST', path: /\/chat$/ })[0].body).toMatchObject({
      file_ids: ['file-1'],
    });
  });

  test.each([
    ['malformed JSON', '{not json'],
    ['a non-array value', JSON.stringify({ id: 'file-1' })],
  ])('ignores %s in remembered selection without blocking history', async (_label, stored) => {
    localStorage.setItem(key('default'), stored);
    installFakeApi();
    render(<App />);

    expect(await screen.findByText('Hello from Topic A')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /included/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
