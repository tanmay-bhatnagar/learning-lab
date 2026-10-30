import { useState } from 'react';

type DraftRange = { firstMessage: number; lastMessage: number };

type Props = {
  topicName: string;
  conversationTitle: string;
  conversationId: string;
  sourceConversationTitle: string;
  progress: string;
  updatedAt: string | null;
  completedMessageCount: number;
  activePathId?: string | null;
  defaultStartIndex: number;
  defaultEndIndex: number;
  ready: boolean;
  loading: boolean;
  busy: boolean;
  saving: boolean;
  drafting: boolean;
  dirty: boolean;
  error: string;
  sourceRange: {
    conversationId: string;
    startIndex: number;
    endIndex: number;
    pathId?: string;
    sessionRevision?: string;
    messageIds?: string[];
  } | null;
  onChange: (progress: string) => void;
  onSave: () => void;
  onRefresh: () => void;
  onDiscardAndRefresh: () => void;
  onDraft: (range: DraftRange) => string | null;
  onStopDraft: () => void;
};

export function TopicProgressPanel({
  topicName,
  conversationTitle,
  conversationId,
  sourceConversationTitle,
  progress,
  updatedAt,
  completedMessageCount,
  activePathId = null,
  defaultStartIndex,
  defaultEndIndex,
  ready,
  loading,
  busy,
  saving,
  drafting,
  dirty,
  error,
  sourceRange,
  onChange,
  onSave,
  onRefresh,
  onDiscardAndRefresh,
  onDraft,
  onStopDraft,
}: Props) {
  const [firstMessage, setFirstMessage] = useState(defaultStartIndex + 1);
  const [lastMessage, setLastMessage] = useState(Math.max(defaultStartIndex + 1, defaultEndIndex));
  const [rangeError, setRangeError] = useState('');
  const hasRange =
    firstMessage >= 1 &&
    lastMessage >= firstMessage &&
    lastMessage <= completedMessageCount &&
    completedMessageCount > 0;

  return (
    <section className="topic-progress-panel" aria-labelledby="topic-progress-title">
      <header className="topic-progress-header">
        <div>
          <span className="eyebrow">SHARED ACROSS THIS TOPIC</span>
          <h2 id="topic-progress-title">Topic progress</h2>
          <p>A plain Markdown note for {topicName}. It can be included with chat context as a compact progress note.</p>
        </div>
        <div className="topic-progress-actions">
          <button type="button" className="secondary" disabled={busy || loading} onClick={onRefresh}>
            Refresh
          </button>
          {dirty && (
            <button type="button" className="secondary" disabled={busy || loading} onClick={onDiscardAndRefresh}>
              Discard changes and load latest
            </button>
          )}
          <button type="button" className="primary" disabled={!ready || !dirty || busy || loading} onClick={onSave}>
            {saving ? 'Saving…' : 'Save progress'}
          </button>
        </div>
      </header>

      {loading && (
        <p className="topic-progress-status" role="status">
          Loading saved progress…
        </p>
      )}
      {!loading && updatedAt && <p className="topic-progress-saved">Saved {new Date(updatedAt).toLocaleString()}</p>}
      {sourceRange && (
        <p className="topic-progress-source">
          Drafted from messages {sourceRange.startIndex + 1}–{sourceRange.endIndex} in {sourceConversationTitle}
          {sourceRange.conversationId === conversationId && sourceRange.pathId && sourceRange.pathId !== activePathId
            ? ', from a different saved answer version'
            : ''}
          .
        </p>
      )}
      {dirty && <p className="topic-progress-note">Unsaved changes stay here until you save them.</p>}
      {dirty && (
        <p className="topic-progress-note">
          A new draft will replace this text only if the draft completes successfully.
        </p>
      )}
      {error && (
        <p className="topic-progress-error" role="alert">
          {error}
        </p>
      )}

      <label className="topic-progress-field">
        <span>Progress note</span>
        <textarea
          aria-label="Topic progress"
          value={progress}
          disabled={!ready}
          onChange={(event) => onChange(event.currentTarget.value)}
          placeholder="Write a plain Markdown note about discussed material, questions, or confusion."
          rows={14}
        />
      </label>

      <section className="topic-progress-draft" aria-labelledby="topic-progress-draft-title">
        <div>
          <h3 id="topic-progress-draft-title">Draft from this chat</h3>
          <p>
            Uses the model and settings selected in Settings with completed messages from {conversationTitle}. Unsent
            text, files, and other conversations are not included.
          </p>
          <p>
            {completedMessageCount === 0
              ? 'No completed saved messages are available to draft from.'
              : `Use saved message numbers 1–${completedMessageCount}. Interrupted turns are excluded from the draft.`}
          </p>
        </div>
        <div className="topic-progress-range">
          <label>
            <span>First message</span>
            <input
              aria-label="First message"
              type="number"
              min={1}
              max={Math.max(1, completedMessageCount)}
              value={firstMessage}
              disabled={!ready || busy || completedMessageCount === 0}
              onChange={(event) => setFirstMessage(Number(event.currentTarget.value))}
            />
          </label>
          <label>
            <span>Last message</span>
            <input
              aria-label="Last message"
              type="number"
              min={1}
              max={Math.max(1, completedMessageCount)}
              value={lastMessage}
              disabled={!ready || busy || completedMessageCount === 0}
              onChange={(event) => setLastMessage(Number(event.currentTarget.value))}
            />
          </label>
          {drafting ? (
            <button type="button" className="secondary" onClick={onStopDraft}>
              Stop draft
            </button>
          ) : (
            <button
              type="button"
              className="secondary"
              disabled={!ready || busy || loading || !hasRange}
              onClick={() => setRangeError(onDraft({ firstMessage, lastMessage }) ?? '')}
            >
              Draft from this chat
            </button>
          )}
        </div>
        {rangeError && (
          <p className="topic-progress-error" role="alert">
            {rangeError}
          </p>
        )}
        {drafting && (
          <p className="topic-progress-status" role="status" aria-live="polite">
            Creating a progress draft…
          </p>
        )}
      </section>
    </section>
  );
}
