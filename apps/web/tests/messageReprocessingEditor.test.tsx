import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, test, vi } from 'vitest';
import { MessageReprocessEditor } from '../src/components/MessageReprocessEditor';
import type { LabFile } from '../src/api/types';

const questionId = '71a92efe-30fb-4e02-97f4-4ed0c707b125';
const files: LabFile[] = [
  { id: 'paper-a', name: 'paper-a.pdf', status: 'ready', parser: 'docling', index_status: 'ready' },
  { id: 'paper-b', name: 'paper-b.pdf', status: 'ready', parser: 'docling', index_status: 'ready' },
];

function renderEditor(onGenerate = vi.fn()) {
  const normalInput = 'Composer draft that must remain untouched';
  const normalSelected = ['paper-b'];
  const onCancel = vi.fn();
  const user = userEvent.setup();
  function Harness() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <textarea aria-label="Message" value={normalInput} readOnly />
        <output aria-label="Current composer files">{normalSelected.join(', ')}</output>
        <button onClick={() => setOpen(true)}>Regenerate answer</button>
        {open && (
          <MessageReprocessEditor
            question={{ id: questionId, role: 'user', content: 'Original question', file_ids: ['paper-a'] }}
            files={files}
            fileIds={['paper-a']}
            model="local-model"
            contextLimit={32768}
            think={false}
            extraSearch={false}
            busy={false}
            onCancel={() => {
              onCancel();
              setOpen(false);
            }}
            onGenerate={onGenerate}
          />
        )}
      </>
    );
  }
  render(<Harness />);
  return { user, normalInput, normalSelected, onCancel, onGenerate };
}

describe('message reprocessing editor', () => {
  test('keeps the normal composer and selected files separate while editing, and does not generate on open', async () => {
    const onGenerate = vi.fn();
    const { user, normalInput, normalSelected } = renderEditor(onGenerate);
    await user.click(screen.getByRole('button', { name: 'Regenerate answer' }));
    const question = screen.getByRole('textbox', { name: 'Question for this answer version' });

    expect(question).toHaveValue('Original question');
    expect(screen.getByRole('checkbox', { name: 'Include paper-a.pdf' })).toBeChecked();
    expect(onGenerate).not.toHaveBeenCalled();

    await user.clear(question);
    await user.type(question, 'Edited copy of the question');
    await user.click(screen.getByRole('checkbox', { name: 'Include paper-b.pdf' }));

    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue(normalInput);
    expect(normalSelected).toEqual(['paper-b']);
    expect(screen.getByLabelText('Current composer files')).toHaveTextContent('paper-b');
    expect(onGenerate).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Generate answer version' }));
    expect(onGenerate).toHaveBeenCalledWith({
      question: 'Edited copy of the question',
      file_ids: ['paper-a', 'paper-b'],
      extra_search: false,
    });
  });

  test('canceling the action editor leaves the normal draft and current files unchanged', async () => {
    const { user, normalInput, normalSelected, onCancel, onGenerate } = renderEditor();
    await user.click(screen.getByRole('button', { name: 'Regenerate answer' }));
    const question = screen.getByRole('textbox', { name: 'Question for this answer version' });
    await user.clear(question);
    await user.type(question, 'Temporary edit');
    await user.click(screen.getByRole('checkbox', { name: 'Include paper-b.pdf' }));
    await user.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(onCancel).toHaveBeenCalledOnce();
    expect(onGenerate).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue(normalInput);
    expect(normalSelected).toEqual(['paper-b']);
    expect(screen.getByLabelText('Current composer files')).toHaveTextContent('paper-b');
  });

  test('does not offer a generation control while another action is busy', () => {
    const onGenerate = vi.fn();
    render(
      <MessageReprocessEditor
        question={{ id: questionId, role: 'user', content: 'Original question', file_ids: ['paper-a'] }}
        files={files}
        fileIds={['paper-a']}
        model="local-model"
        contextLimit={32768}
        think={false}
        extraSearch={false}
        busy
        onCancel={vi.fn()}
        onGenerate={onGenerate}
      />,
    );

    expect(screen.getByRole('button', { name: 'Generate answer version' })).toBeDisabled();
  });

  test('keeps unavailable original files visible until the learner removes them', async () => {
    const onGenerate = vi.fn();
    const user = userEvent.setup();
    render(
      <MessageReprocessEditor
        question={{ id: questionId, role: 'user', content: 'Original question', file_ids: ['missing-paper'] }}
        files={files}
        fileIds={['missing-paper']}
        model="local-model"
        contextLimit={32768}
        think={false}
        extraSearch={false}
        busy={false}
        onCancel={vi.fn()}
        onGenerate={onGenerate}
      />,
    );

    const unavailable = screen.getByRole('checkbox', { name: /unavailable document.*missing-paper/i });
    expect(unavailable).toBeChecked();
    expect(screen.getByRole('button', { name: 'Generate answer version' })).toBeDisabled();
    expect(screen.getByText(/remove unavailable documents before generating/i)).toBeInTheDocument();
    await user.click(unavailable);
    await user.click(screen.getByRole('button', { name: 'Generate answer version' }));

    expect(onGenerate).toHaveBeenCalledWith({
      question: 'Original question',
      file_ids: [],
      extra_search: false,
    });
  });

  test('shows why generation is unavailable when the current model is missing', () => {
    render(
      <MessageReprocessEditor
        question={{ id: questionId, role: 'user', content: 'Original question', file_ids: [] }}
        files={files}
        fileIds={[]}
        model=""
        contextLimit={32768}
        think={false}
        extraSearch={false}
        busy={false}
        onCancel={vi.fn()}
        onGenerate={vi.fn()}
      />,
    );

    expect(screen.getByRole('button', { name: 'Generate answer version' })).toBeDisabled();
    expect(screen.getByText(/choose a local model before generating/i)).toBeInTheDocument();
  });

  test('allows extra search only while a ready indexed file is selected', async () => {
    const user = userEvent.setup();
    render(
      <MessageReprocessEditor
        question={{ id: questionId, role: 'user', content: 'Original question', file_ids: ['paper-a'] }}
        files={[
          ...files,
          { id: 'markdown', name: 'notes.md', status: 'ready', parser: 'markitdown', index_status: 'not_indexed' },
        ]}
        fileIds={['paper-a']}
        model="local-model"
        contextLimit={32768}
        think={false}
        extraSearch={false}
        busy={false}
        onCancel={vi.fn()}
        onGenerate={vi.fn()}
      />,
    );

    const extraSearch = screen.getByRole('checkbox', { name: 'Allow extra search' });
    expect(extraSearch).toBeEnabled();
    await user.click(screen.getByRole('checkbox', { name: 'Include paper-a.pdf' }));
    await user.click(screen.getByRole('checkbox', { name: 'Include notes.md' }));
    expect(extraSearch).toBeDisabled();
  });
});
