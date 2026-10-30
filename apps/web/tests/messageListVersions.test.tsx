import { createRef, type ComponentProps } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { Message, Model, StreamEvent } from '../src/api/types';
import type { MessageVersioning } from '../src/state/topicSession';
import type { MessageReprocessDraft } from '../src/components/MessageReprocessEditor';
import { MessageList } from '../src/components/MessageList';

const questionId = '22222222-2222-4222-8222-222222222222';
const originalAnswerId = '33333333-3333-4333-8333-333333333333';
const activePathId = '11111111-1111-4111-8111-111111111111';
const alternateQuestionId = '44444444-4444-4444-8444-444444444444';
const alternateAnswerId = '55555555-5555-4555-8555-555555555555';
const alternatePathId = '66666666-6666-4666-8666-666666666666';
const interruptedQuestionId = '77777777-7777-4777-8777-777777777777';
const interruptedAnswerId = '88888888-8888-4888-8888-888888888888';
const interruptedPathId = '99999999-9999-4999-8999-999999999999';
const currentModel: Model = {
  id: 'model-a',
  name: 'Model A',
  display_name: 'Model A',
  thinking: { type: 'none' },
};

const messages: Message[] = [
  { id: questionId, role: 'user', content: 'Original question', file_ids: ['file-a'] },
  { id: originalAnswerId, role: 'assistant', content: 'Original answer', model: 'model-a' },
];

const versioning: MessageVersioning = {
  session_revision: 'a'.repeat(64),
  active_path_id: activePathId,
  paths: [
    { id: activePathId, message_ids: [questionId, originalAnswerId] },
    {
      id: alternatePathId,
      message_ids: [alternateQuestionId, alternateAnswerId],
      origin: { path_id: activePathId, question_message_id: questionId },
    },
    {
      id: interruptedPathId,
      message_ids: [interruptedQuestionId, interruptedAnswerId],
      origin: { path_id: activePathId, question_message_id: questionId },
    },
  ],
  versions: [
    {
      question_message_id: questionId,
      alternatives: [
        { message_id: questionId, path_id: activePathId, status: 'saved', selected: true },
        { message_id: alternateQuestionId, path_id: alternatePathId, status: 'completed', selected: false },
        { message_id: interruptedQuestionId, path_id: interruptedPathId, status: 'interrupted', selected: false },
      ],
    },
  ],
};

const candidateEvents: StreamEvent[] = [{ type: 'token', text: 'Candidate answer text' }];

function renderMessageList(extra: Partial<ComponentProps<typeof MessageList>> = {}) {
  const onSelectPath = vi.fn();
  const onGenerateReprocess = vi.fn<(id: string, draft: MessageReprocessDraft) => void>();
  const props: ComponentProps<typeof MessageList> = {
    messages,
    models: [],
    topic: 'topic-a',
    files: [],
    sending: false,
    currentModel,
    bottomRef: createRef<HTMLDivElement>(),
    onStarterPrompt: vi.fn(),
    versioning,
    onSelectPath,
    onGenerateReprocess,
    ...extra,
  };
  const view = render(<MessageList {...props} />);
  return { ...view, onSelectPath, onGenerateReprocess };
}

test('shows saved answer versions and selecting one only changes the selected path', async () => {
  const user = userEvent.setup();
  const { onSelectPath, onGenerateReprocess } = renderMessageList();

  const selector = screen.getByRole('combobox', { name: /answer version/i });
  await user.selectOptions(selector, alternatePathId);

  expect(onSelectPath).toHaveBeenCalledWith(alternatePathId);
  expect(onGenerateReprocess).not.toHaveBeenCalled();
});

test('a new answer-version draft starts with extra search off even when the composer option is on', async () => {
  const user = userEvent.setup();
  renderMessageList({
    extraSearch: true,
    files: [{ id: 'file-a', name: 'Paper.pdf', status: 'ready', parser: 'docling', index_status: 'ready' }],
  });

  await user.click(screen.getByRole('button', { name: /create another answer version/i }));

  expect(screen.getByRole('checkbox', { name: 'Allow extra search' })).not.toBeChecked();
});

test('selecting an interrupted version makes no model call and allows a later explicit regeneration', async () => {
  const user = userEvent.setup();
  const { rerender, onSelectPath, onGenerateReprocess } = renderMessageList();
  const selector = screen.getByRole('combobox', { name: /answer version/i });
  await user.selectOptions(selector, interruptedPathId);

  expect(onSelectPath).toHaveBeenCalledWith(interruptedPathId);
  expect(onGenerateReprocess).not.toHaveBeenCalled();

  rerender(
    <MessageList
      {...{
        messages: [
          { id: interruptedQuestionId, role: 'user', content: 'Interrupted question', file_ids: [] },
          { id: interruptedAnswerId, role: 'assistant', content: 'Partial answer', incomplete: true },
        ],
        models: [],
        topic: 'topic-a',
        files: [],
        sending: false,
        currentModel,
        bottomRef: createRef<HTMLDivElement>(),
        onStarterPrompt: vi.fn(),
        versioning: {
          ...versioning,
          active_path_id: interruptedPathId,
          versions: [
            {
              question_message_id: interruptedQuestionId,
              alternatives: [
                {
                  message_id: interruptedQuestionId,
                  path_id: interruptedPathId,
                  status: 'interrupted',
                  selected: true,
                },
              ],
            },
          ],
        },
        onSelectPath,
        onGenerateReprocess,
      }}
    />,
  );
  await user.click(screen.getByRole('button', { name: /create another answer version/i }));
  await user.click(screen.getByRole('button', { name: 'Generate answer version' }));

  expect(onGenerateReprocess).toHaveBeenCalledWith(
    interruptedQuestionId,
    expect.objectContaining({ question: 'Interrupted question' }),
  );
});

test('keeps an open edited question draft when canonical answer selection rerenders', async () => {
  const user = userEvent.setup();
  const { rerender, onGenerateReprocess } = renderMessageList();
  await user.click(screen.getByRole('button', { name: /create another answer version/i }));
  const questionEditor = screen.getByRole('textbox', { name: /question for this answer version/i });
  await user.clear(questionEditor);
  await user.type(questionEditor, 'My edited version question');

  rerender(
    <MessageList
      {...{
        messages,
        models: [],
        topic: 'topic-a',
        files: [{ id: 'file-a', name: 'paper-a.pdf', status: 'ready', parser: 'docling', index_status: 'ready' }],
        sending: false,
        currentModel,
        bottomRef: createRef<HTMLDivElement>(),
        onStarterPrompt: vi.fn(),
        versioning: { ...versioning, session_revision: 'd'.repeat(64) },
        onSelectPath: vi.fn(),
        onGenerateReprocess,
      }}
    />,
  );

  expect(screen.getByRole('textbox', { name: /question for this answer version/i })).toHaveValue(
    'My edited version question',
  );
  await user.click(screen.getByRole('button', { name: 'Generate answer version' }));
  expect(onGenerateReprocess).toHaveBeenCalledWith(
    questionId,
    expect.objectContaining({ question: 'My edited version question', file_ids: ['file-a'] }),
  );
});

test('preserves the open regeneration draft but disables generation if canonical history hides its target', async () => {
  const user = userEvent.setup();
  const onGenerateReprocess = vi.fn();
  const { rerender } = renderMessageList({ onGenerateReprocess });
  await user.click(screen.getByRole('button', { name: /create another answer version/i }));
  const editor = screen.getByRole('textbox', { name: /question for this answer version/i });
  await user.clear(editor);
  await user.type(editor, 'Keep this draft after a conflict');

  rerender(
    <MessageList
      {...{
        messages: [
          { id: alternateQuestionId, role: 'user', content: 'Previously edited question', file_ids: ['file-a'] },
          { id: alternateAnswerId, role: 'assistant', content: 'Previously saved alternate answer' },
        ],
        models: [],
        topic: 'topic-a',
        files: [{ id: 'file-a', name: 'paper-a.pdf', status: 'ready', parser: 'docling', index_status: 'ready' }],
        sending: false,
        currentModel,
        bottomRef: createRef<HTMLDivElement>(),
        onStarterPrompt: vi.fn(),
        versioning: {
          ...versioning,
          active_path_id: alternatePathId,
          versions: [
            {
              question_message_id: alternateQuestionId,
              alternatives: [
                { message_id: alternateQuestionId, path_id: alternatePathId, status: 'completed', selected: true },
              ],
            },
          ],
        },
        onSelectPath: vi.fn(),
        onGenerateReprocess,
      }}
    />,
  );

  expect(screen.getByRole('textbox', { name: /question for this answer version/i })).toHaveValue(
    'Keep this draft after a conflict',
  );
  expect(screen.getByRole('button', { name: 'Generate answer version' })).toBeDisabled();
  expect(screen.getByText(/this question is no longer on the active conversation/i)).toBeInTheDocument();
  expect(onGenerateReprocess).not.toHaveBeenCalled();
});

test('shows candidate output separately from saved messages and routes Stop to the candidate request', async () => {
  const user = userEvent.setup();
  const onStopReprocessing = vi.fn();
  renderMessageList({
    candidate: { questionId, events: candidateEvents, generating: true },
    onStopReprocessing,
  });

  expect(screen.getByText('Candidate answer text')).toBeInTheDocument();
  expect(screen.getByRole('status', { name: /new answer version/i })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /stop.*answer version/i }));
  expect(onStopReprocessing).toHaveBeenCalledOnce();
  expect(screen.getByText('Original answer')).toBeInTheDocument();
});

test('keeps an unconfirmed candidate visible with a saved-status notice after refresh failure', () => {
  renderMessageList({ candidate: { questionId, events: candidateEvents, generating: false } });

  expect(screen.getByText('Candidate answer text')).toBeInTheDocument();
  expect(screen.getByText(/could not confirm whether this answer was saved/i)).toBeInTheDocument();
  expect(screen.getByText('Original answer')).toBeInTheDocument();
});
