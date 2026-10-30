import { BookOpen, ChevronRight, FlaskConical, LoaderCircle, Sparkles } from 'lucide-react';
import { useState } from 'react';
import type { LabFile, Message, Model, StreamEvent } from '../api/types';
import { modelLabel } from '../modelControls';
import { MessageSources } from '../citations';
import { originalPdfUrl } from '../api/urls';
import { RichText } from './RichText';
import { PrerequisiteSnapshot } from './PrerequisiteSnapshot';
import { EvidenceSearchDisclosure } from './EvidenceSearchDisclosure';
import { MessageReprocessEditor, type MessageReprocessDraft } from './MessageReprocessEditor';
import { candidatePreview, isReprocessableQuestion, type MessageVersioning } from '../state/messageReprocessing';

type Props = {
  messages: Message[];
  models: Model[];
  topic: string;
  files: LabFile[];
  sending: boolean;
  busy?: boolean;
  bottomRef: React.RefObject<HTMLDivElement | null>;
  onStarterPrompt: (text: string) => void;
  versioning?: MessageVersioning;
  currentModel?: Model;
  contextLimit?: number;
  think?: boolean | string | null;
  extraSearch?: boolean;
  candidate?: { questionId: string; events: StreamEvent[]; generating: boolean } | null;
  onSelectPath?: (pathId: string) => void;
  onGenerateReprocess?: (questionId: string, draft: MessageReprocessDraft) => Promise<boolean> | void;
  onStopReprocessing?: () => void;
};

export function MessageList({
  messages,
  models,
  topic,
  files,
  sending,
  busy = sending,
  bottomRef,
  onStarterPrompt,
  versioning = null,
  currentModel,
  contextLimit = 32768,
  think,
  extraSearch = false,
  candidate = null,
  onSelectPath,
  onGenerateReprocess,
  onStopReprocessing,
}: Props) {
  const [editingQuestion, setEditingQuestion] = useState<(Message & { id: string }) | null>(null);
  const candidateText = candidatePreview(candidate?.events ?? []);
  const editorReason =
    (editingQuestion && !messages.some((message) => message.id === editingQuestion.id)) ||
    (editingQuestion && !isReprocessableQuestion(editingQuestion, versioning))
      ? 'This question is no longer on the active conversation. Select it again before generating another answer.'
      : null;
  const renderEditor = () =>
    editingQuestion ? (
      <MessageReprocessEditor
        key={editingQuestion.id}
        question={editingQuestion}
        files={files}
        fileIds={editingQuestion.file_ids ?? []}
        model={currentModel?.id ?? ''}
        contextLimit={contextLimit}
        think={think}
        extraSearch={extraSearch}
        busy={busy}
        generationDisabledReason={editorReason}
        onCancel={() => setEditingQuestion(null)}
        onGenerate={(draft) => {
          if (!onGenerateReprocess) return;
          const result = onGenerateReprocess(editingQuestion.id, draft);
          if (result && typeof result.then === 'function') {
            const targetId = editingQuestion.id;
            void result.then((confirmed) => {
              if (confirmed) {
                setEditingQuestion((current) => (current?.id === targetId ? null : current));
              }
            });
          }
        }}
      />
    ) : null;
  const renderCandidate = () =>
    candidate ? (
      <section className="reprocess-candidate" role="status" aria-label="New answer version">
        <strong>{candidate.generating ? 'Generating another answer…' : 'Answer not confirmed'}</strong>
        {candidateText.thinking && (
          <details className="thinking-block">
            <summary>
              <Sparkles size={13} /> Thinking
            </summary>
            <RichText text={candidateText.thinking} />
          </details>
        )}
        {candidateText.content && <RichText text={candidateText.content} />}
        {!candidate.generating && (
          <p className="muted small">
            We could not confirm whether this answer was saved. Reload the conversation to check.
          </p>
        )}
        {candidate.generating && onStopReprocessing && (
          <button type="button" className="secondary" onClick={onStopReprocessing}>
            Stop answer version
          </button>
        )}
      </section>
    ) : null;

  if (!messages.length) {
    return (
      <div className="chat-empty">
        <span className="hero-icon">
          <Sparkles size={30} />
        </span>
        <span className="eyebrow">ROOM TO THINK</span>
        <h2>Follow your curiosity.</h2>
        <p>
          Ask a question, explore an idea, or make sense of your reading.
          <br />
          Everything here stays with this topic.
        </p>
        <div className="starter-grid">
          {[
            { label: 'Explain a concept step by step', prompt: 'Explain this concept step by step: ' },
            { label: 'Help me explore a question', prompt: 'Help me explore this question: ' },
            {
              label: 'Find connections in my reading',
              prompt: 'Find connections in the selected reading, focusing on: ',
            },
          ].map(({ label, prompt }) => (
            <button key={label} onClick={() => onStarterPrompt(prompt)}>
              <BookOpen size={17} />
              <span>{label}</span>
              <ChevronRight size={15} />
            </button>
          ))}
        </div>
        {renderCandidate()}
        {renderEditor()}
      </div>
    );
  }

  return (
    <div className="message-list">
      {messages.map((message, i) => {
        const reprocessable = isReprocessableQuestion(message, versioning);
        const versions = reprocessable
          ? (versioning?.versions.find((version) => version.question_message_id === message.id)?.alternatives ?? [])
          : [];
        const selectedVersion = versions.find((version) => version.selected);
        const candidateForMessage = candidate?.questionId === message.id;
        return (
          <article
            className={`message ${message.role === 'user' ? 'user' : 'assistant'}`}
            key={message.id ?? `${message.role}-${i}`}
          >
            <div className="message-avatar">{message.role === 'user' ? 'Y' : <FlaskConical size={17} />}</div>
            <div className="message-body">
              <div className="message-author">
                {message.role === 'user' ? 'You' : message.role === 'assistant' ? 'Learning Lab' : message.role}
                {message.role === 'assistant' && message.model && (
                  <span className="message-model">
                    {modelLabel(models.find((m) => m.id === message.model) || message.model)}
                  </span>
                )}
              </div>
              {message.thinking && (
                <details className="thinking-block" open={sending && i === messages.length - 1 && !message.content}>
                  <summary>
                    <Sparkles size={13} /> Thinking
                  </summary>
                  <RichText text={message.thinking} />
                </details>
              )}
              {message.content && <RichText text={message.content} />}{' '}
              {message.role === 'assistant' && message.retrieval?.evidence_search && (
                <EvidenceSearchDisclosure
                  metadata={message.retrieval.evidence_search}
                  citationCount={message.retrieval.citations.length}
                />
              )}
              {message.prerequisite_import && (
                <PrerequisiteSnapshot metadata={message.prerequisite_import} topic={topic} files={files} />
              )}
              {message.summary_import && (
                <div className="summary-import-meta">
                  {(() => {
                    const metadata = message.summary_import;
                    const sourceFile = files.find((file) => file.id === metadata.file_id);
                    return (
                      <>
                        <strong>Generated section summary</strong>
                        <span>{metadata.section_title}</span>
                        <span>{metadata.model}</span>
                        <time dateTime={metadata.summary_created_at}>
                          {new Date(metadata.summary_created_at).toLocaleString()}
                        </time>
                        <span>Snapshot added to this conversation; it is not verbatim document text.</span>
                        <div className="map-pages" aria-label="Imported summary sources">
                          {metadata.sources.map((source) => {
                            const validPages = source.pages.filter(
                              (page) =>
                                page > 0 &&
                                sourceFile?.status === 'ready' &&
                                (sourceFile.page_count == null || page <= sourceFile.page_count),
                            );
                            return (
                              <span className="summary-import-source" key={source.label}>
                                <strong>[{source.label}]</strong>
                                {validPages.map((page) => (
                                  <a
                                    key={page}
                                    href={originalPdfUrl(topic, metadata.file_id, page)}
                                    target="_blank"
                                    rel="noreferrer"
                                  >
                                    Page {page}
                                  </a>
                                ))}
                                {source.pages.length === 0 && <span>Page unknown</span>}
                                {source.pages.length > validPages.length && source.pages.length > 0 && (
                                  <span>Page unavailable</span>
                                )}
                              </span>
                            );
                          })}
                        </div>
                      </>
                    );
                  })()}
                </div>
              )}
              {!message.content && sending && i === messages.length - 1 && (
                <div className="generating">
                  <LoaderCircle className="spin" size={14} /> {message.thinking ? 'Reasoning…' : 'Waiting for model…'}
                </div>
              )}
              {message.role === 'user' && message.chat_operation?.status === 'interrupted' && (
                <span className="interrupted">
                  Interrupted. No complete answer was saved. Nothing restarted automatically.
                </span>
              )}
              {message.chat_operation?.recovery_warning && (
                <span className="interrupted">
                  Saved chat diagnostics could not be reconciled. Saved messages are preserved.
                </span>
              )}
              {message.incomplete && <span className="interrupted">Response incomplete</span>}
              {message.role === 'assistant' && (
                <MessageSources topic={topic} files={files} retrieval={message.retrieval} />
              )}
              {reprocessable && onGenerateReprocess && (
                <button
                  type="button"
                  className="text-button reprocess-message-action"
                  disabled={busy}
                  onClick={() => setEditingQuestion(message)}
                >
                  Create another answer version
                </button>
              )}
              {reprocessable && versions.length > 1 && selectedVersion && (
                <label className="message-version-control">
                  Answer version
                  <select
                    aria-label={`Answer version for ${message.content}`}
                    value={selectedVersion.path_id}
                    disabled={busy}
                    onChange={(event) => onSelectPath?.(event.currentTarget.value)}
                  >
                    {versions.map((version, versionIndex) => (
                      <option
                        key={`${version.path_id}:${version.message_id}`}
                        value={version.path_id}
                        disabled={version.status !== 'saved' && version.status !== 'completed'}
                      >
                        Answer {versionIndex + 1} ·{' '}
                        {version.selected ? 'Current' : version.status === 'saved' ? 'Saved' : version.status}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {candidateForMessage && renderCandidate()}
            </div>
          </article>
        );
      })}
      {renderEditor()}
      {candidate && !messages.some((message) => message.id === candidate.questionId) && renderCandidate()}
      <div ref={bottomRef} />
    </div>
  );
}
