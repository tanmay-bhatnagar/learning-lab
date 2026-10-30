import { useState } from 'react';
import type { LabFile, Message } from '../api/types';
import { modelLabel } from '../modelControls';
import { isSelectable } from '../domain/files';

export type MessageReprocessDraft = {
  question: string;
  file_ids: string[];
  extra_search: boolean;
};

type Props = {
  question: Message & { id: string };
  files: LabFile[];
  fileIds: string[];
  model: string;
  contextLimit: number;
  think: boolean | string | null | undefined;
  extraSearch: boolean;
  busy: boolean;
  generationDisabledReason?: string | null;
  onCancel: () => void;
  onGenerate: (draft: MessageReprocessDraft) => void;
};

function hasSearchableFile(fileIds: string[], files: LabFile[]): boolean {
  return fileIds.some((id) =>
    files.some((file) => file.id === id && isSelectable(file) && file.index_status === 'ready'),
  );
}

function thinkingDescription(value: Props['think']): string {
  if (value === true) return 'on';
  if (value === false) return 'off';
  return value || 'standard';
}

export function MessageReprocessEditor({
  question,
  files,
  fileIds,
  model,
  contextLimit,
  think,
  extraSearch,
  busy,
  generationDisabledReason,
  onCancel,
  onGenerate,
}: Props) {
  const [questionDraft, setQuestionDraft] = useState(question.content);
  const [selectedFileIds, setSelectedFileIds] = useState(() => [...new Set(fileIds)]);
  const [extraSearchDraft, setExtraSearchDraft] = useState(() => extraSearch && hasSearchableFile(fileIds, files));
  const selectableFileIds = [...new Set([...selectedFileIds, ...files.map((file) => file.id)])];
  const searchAvailable = hasSearchableFile(selectedFileIds, files);
  const hasUnavailableSelection = selectedFileIds.some((fileId) => {
    const file = files.find((item) => item.id === fileId);
    return !file || !isSelectable(file);
  });
  const disabledReason =
    generationDisabledReason ??
    (!model
      ? 'Choose a local model before generating another answer.'
      : hasUnavailableSelection
        ? 'Remove unavailable documents before generating this answer.'
        : null);
  const questionInputId = `reprocess-question-${question.id}`;

  const toggleFile = (fileId: string, checked: boolean) => {
    const nextFileIds = checked
      ? [...selectedFileIds, fileId]
      : selectedFileIds.filter((selectedId) => selectedId !== fileId);
    setSelectedFileIds([...new Set(nextFileIds)]);
    if (!hasSearchableFile(nextFileIds, files)) setExtraSearchDraft(false);
  };

  const generate = () => {
    const trimmedQuestion = questionDraft.trim();
    if (busy || !trimmedQuestion) return;
    onGenerate({
      question: trimmedQuestion,
      file_ids: [...selectedFileIds],
      extra_search: searchAvailable && extraSearchDraft,
    });
  };

  return (
    <section className="message-reprocess-editor" aria-label="Create another answer version">
      <h3>Create another answer version</h3>
      <p className="muted">
        Uses the conversation up to this question together with your current learning context. Later messages stay with
        their existing answer version.
      </p>
      <label className="field" htmlFor={questionInputId}>
        Question for this answer version
        <textarea
          id={questionInputId}
          value={questionDraft}
          disabled={busy}
          onChange={(event) => setQuestionDraft(event.currentTarget.value)}
        />
      </label>
      <fieldset className="message-reprocess-files">
        <legend>Documents for this answer version</legend>
        {selectableFileIds.length ? (
          selectableFileIds.map((fileId) => {
            const file = files.find((item) => item.id === fileId);
            const checked = selectedFileIds.includes(fileId);
            const name = file?.name ?? `unavailable document ${fileId}`;
            const unavailable = !file || !isSelectable(file);
            return (
              <label className="message-reprocess-file" key={fileId}>
                <input
                  type="checkbox"
                  aria-label={file ? `Include ${name}` : `Include unavailable document ${fileId}`}
                  checked={checked}
                  disabled={busy || (!checked && unavailable)}
                  onChange={(event) => toggleFile(fileId, event.currentTarget.checked)}
                />
                <span>
                  <strong>{name}</strong>
                  {file && <span className="muted small">{file.status}</span>}
                  {unavailable && checked && (
                    <span className="muted small">This saved document is unavailable. Uncheck it to remove it.</span>
                  )}
                </span>
              </label>
            );
          })
        ) : (
          <p className="muted">No documents are selected. You can generate without documents.</p>
        )}
      </fieldset>
      <label className="message-reprocess-search">
        <input
          type="checkbox"
          aria-label="Allow extra search"
          checked={searchAvailable && extraSearchDraft}
          disabled={busy || !searchAvailable}
          onChange={(event) => setExtraSearchDraft(event.currentTarget.checked)}
        />
        <span>Allow one extra search in the selected indexed documents</span>
      </label>
      {!searchAvailable && <p className="muted small">Select a ready, indexed document to allow extra search.</p>}
      <p className="muted small">
        Current local model: {model ? modelLabel(model) : 'Unavailable'} · Context: {contextLimit.toLocaleString()} ·
        Thinking: {thinkingDescription(think)}
      </p>
      {disabledReason && (
        <p className="muted small" role="status">
          {disabledReason}
        </p>
      )}
      <div className="message-reprocess-actions">
        <button type="button" className="secondary" onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          className="primary"
          disabled={busy || !questionDraft.trim() || !!disabledReason}
          onClick={generate}
        >
          Generate answer version
        </button>
      </div>
    </section>
  );
}
