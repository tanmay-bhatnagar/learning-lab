import type { LabFile, Message, Model } from '../api/types';
import type { StreamEvent } from '../api/types';
import type { MessageVersioning } from '../state/messageReprocessing';
import type { MessageReprocessDraft } from './MessageReprocessEditor';
import type { ContextMeter as Meter } from '../domain/contextMeter';
import type { EvidenceSearchProgress } from '../domain/evidenceSearch';
import { Composer } from './Composer';
import { GoalEditor } from './GoalEditor';
import { MessageList } from './MessageList';
import { LoaderCircle } from 'lucide-react';

type Props = {
  messages: Message[];
  models: Model[];
  topic: string;
  conversation: string;
  files: LabFile[];
  goalDraft: string;
  goalSavable: boolean;
  goalSaving: boolean;
  goalNotice: string;
  input: string;
  sending: boolean;
  busy: boolean;
  topicReady: boolean;
  follow: boolean;
  selectedCount: number;
  extraSearch: boolean;
  extraSearchAvailable: boolean;
  searchProgress: EvidenceSearchProgress | null;
  activeModel?: Model;
  modelError: string;
  meter: Meter;
  contextLimit: number;
  versioning: MessageVersioning;
  candidate: { questionId: string; events: StreamEvent[]; generating: boolean } | null;
  bottomRef: React.RefObject<HTMLDivElement | null>;
  thinkValue: (model?: Model) => boolean | string | undefined;
  onGoalChange: (value: string) => void;
  onGoalSubmit: (event: React.FormEvent) => void;
  onInputChange: (value: string) => void;
  onSend: (event: React.FormEvent) => void;
  onStop: () => void;
  onScroll: (event: React.UIEvent<HTMLDivElement>) => void;
  onFollowLatest: () => void;
  onOpenFiles: () => void;
  onOpenSettings: () => void;
  onThinkChange: (value: boolean | string, modelId?: string) => void;
  onRetryConnection: () => void;
  onStarterPrompt: (text: string) => void;
  onExtraSearchChange: (enabled: boolean) => void;
  onSelectPath: (pathId: string) => void;
  onGenerateReprocess: (questionId: string, draft: MessageReprocessDraft) => Promise<boolean>;
  onStopReprocessing: () => void;
};

function progressLabel(progress: EvidenceSearchProgress): string {
  switch (progress.stage) {
    case 'deciding':
      return 'Checking the selected documents…';
    case 'searching':
      return 'Searching the selected documents…';
    case 'answering':
      return 'Preparing an answer…';
  }
}

export function ChatPanel({
  messages,
  models,
  topic,
  conversation,
  files,
  goalDraft,
  goalSavable,
  goalSaving,
  goalNotice,
  input,
  sending,
  busy,
  topicReady,
  follow,
  selectedCount,
  extraSearch,
  extraSearchAvailable,
  searchProgress,
  activeModel,
  modelError,
  meter,
  contextLimit,
  versioning,
  candidate,
  bottomRef,
  thinkValue,
  onGoalChange,
  onGoalSubmit,
  onInputChange,
  onSend,
  onStop,
  onScroll,
  onFollowLatest,
  onOpenFiles,
  onOpenSettings,
  onThinkChange,
  onRetryConnection,
  onStarterPrompt,
  onExtraSearchChange,
  onSelectPath,
  onGenerateReprocess,
  onStopReprocessing,
}: Props) {
  return (
    <>
      <GoalEditor
        goalDraft={goalDraft}
        goalSavable={goalSavable}
        goalSaving={goalSaving}
        goalNotice={goalNotice}
        busy={busy}
        topicReady={topicReady}
        onChange={onGoalChange}
        onSubmit={onGoalSubmit}
      />
      <div className="conversation" onScroll={onScroll}>
        {searchProgress && (
          <div className="extra-search-progress" role="status" aria-live="polite" aria-label="Extra search progress">
            <LoaderCircle className="spin" size={14} aria-hidden="true" />
            <span>{progressLabel(searchProgress)}</span>
            {searchProgress.warning && <span>{searchProgress.warning}</span>}
          </div>
        )}
        <MessageList
          key={`${topic}:${conversation}`}
          messages={messages}
          models={models}
          topic={topic}
          files={files}
          sending={sending}
          busy={busy}
          bottomRef={bottomRef}
          onStarterPrompt={onStarterPrompt}
          versioning={versioning}
          currentModel={activeModel}
          contextLimit={contextLimit}
          think={thinkValue(activeModel)}
          extraSearch={extraSearch}
          candidate={candidate}
          onSelectPath={onSelectPath}
          onGenerateReprocess={onGenerateReprocess}
          onStopReprocessing={onStopReprocessing}
        />
      </div>
      <Composer
        input={input}
        sending={sending}
        busy={busy}
        topicReady={topicReady}
        follow={follow}
        hasMessages={messages.length > 0}
        selectedCount={selectedCount}
        extraSearch={extraSearch}
        extraSearchAvailable={extraSearchAvailable}
        activeModel={activeModel}
        modelError={modelError}
        meter={meter}
        bottomRef={bottomRef}
        thinkValue={thinkValue}
        onInputChange={onInputChange}
        onSend={onSend}
        onStop={onStop}
        onFollowLatest={onFollowLatest}
        onOpenFiles={onOpenFiles}
        onOpenSettings={onOpenSettings}
        onThinkChange={onThinkChange}
        onRetryConnection={onRetryConnection}
        onExtraSearchChange={onExtraSearchChange}
      />
    </>
  );
}
