import type { TopicProgress, TopicProgressDraft } from '../api/topicProgress';
import type { Message } from '../api/types';

export type TopicProgressSourceRange = {
  conversationId: string;
  startIndex: number;
  endIndex: number;
  pathId?: string;
  sessionRevision?: string;
  messageIds?: string[];
};

export type TopicProgressEditor = {
  topicId: string;
  record: TopicProgress | null;
  candidate: string;
  baseRevision: number;
  editRevision: number;
  sourceRange: TopicProgressSourceRange | null;
  error: string;
};

export type TopicProgressEditorAction =
  | { type: 'loaded'; record: TopicProgress }
  | { type: 'refreshed'; record: TopicProgress; discardCandidate: boolean }
  | { type: 'edited'; candidate: string }
  | {
      type: 'drafted';
      draft: TopicProgressDraft;
      conversationId: string;
      expectedEditRevision: number;
    }
  | { type: 'saved'; record: TopicProgress; expectedEditRevision: number }
  | { type: 'failed'; message: string }
  | { type: 'clearedError' };

export function emptyTopicProgressEditor(topicId: string): TopicProgressEditor {
  return {
    topicId,
    record: null,
    candidate: '',
    baseRevision: 0,
    editRevision: 0,
    sourceRange: null,
    error: '',
  };
}

export function topicProgressIsDirty(editor: TopicProgressEditor): boolean {
  return editor.candidate !== (editor.record?.progress ?? '');
}

function unfinishedOperation(message: Message | undefined): boolean {
  return message?.role === 'user' && message.chat_operation != null && message.chat_operation.status !== 'completed';
}

export function completedTopicProgressMessageCount(messages: readonly Message[]): number {
  let count = messages.length;
  while (count > 0 && (messages[count - 1]?.incomplete || unfinishedOperation(messages[count - 1]))) {
    const last = messages[count - 1];
    const previous = messages[count - 2];
    count -= last?.role === 'assistant' && previous?.role === 'user' ? 2 : 1;
  }
  return count;
}

export function defaultTopicProgressMessageRange(
  messages: readonly Message[],
  limit = 12,
): { startIndex: number; endIndex: number } {
  const endLimit = completedTopicProgressMessageCount(messages);
  let segmentStart = 0;
  let latestStart = 0;
  let latestEnd = 0;

  for (let index = 0; index < endLimit; index += 1) {
    const message = messages[index];
    const following = messages[index + 1];
    const interrupted =
      unfinishedOperation(message) ||
      message?.incomplete ||
      (message?.role === 'user' && following?.role === 'assistant' && following.incomplete);

    if (interrupted) {
      if (segmentStart < index) {
        latestStart = segmentStart;
        latestEnd = index;
      }
      segmentStart = index + 1;
      if (message?.role === 'user' && following?.role === 'assistant' && following.incomplete) {
        index += 1;
        segmentStart = index + 1;
      }
    }
  }

  if (segmentStart < endLimit) {
    latestStart = segmentStart;
    latestEnd = endLimit;
  }

  if (latestEnd <= latestStart) return { startIndex: 0, endIndex: 0 };
  const safeLimit = Number.isInteger(limit) && limit > 0 ? limit : 12;
  return { startIndex: Math.max(latestStart, latestEnd - safeLimit), endIndex: latestEnd };
}

export function topicProgressRangeIsComplete(
  messages: readonly Message[],
  startIndex: number,
  endIndex: number,
): boolean {
  if (!Number.isInteger(startIndex) || !Number.isInteger(endIndex) || startIndex < 0 || endIndex <= startIndex) {
    return false;
  }
  if (endIndex > completedTopicProgressMessageCount(messages)) return false;
  for (let index = startIndex; index < endIndex; index += 1) {
    const message = messages[index];
    const following = messages[index + 1];
    if (
      !message ||
      unfinishedOperation(message) ||
      message.incomplete ||
      (message.role === 'user' && following?.role === 'assistant' && following.incomplete)
    ) {
      return false;
    }
  }
  return true;
}

export function topicProgressEditorReducer(
  editor: TopicProgressEditor,
  action: TopicProgressEditorAction,
): TopicProgressEditor {
  switch (action.type) {
    case 'loaded':
      if (topicProgressIsDirty(editor)) {
        return {
          ...editor,
          error: 'Unsaved progress changes are still here. Save or discard them before loading saved progress.',
        };
      }
      return {
        ...editor,
        record: action.record,
        candidate: action.record.progress,
        baseRevision: action.record.revision,
        sourceRange: null,
        error: '',
      };
    case 'refreshed':
      if (topicProgressIsDirty(editor) && !action.discardCandidate) {
        return { ...editor, error: 'Unsaved progress changes are still here. Save or discard them before refreshing.' };
      }
      return {
        ...editor,
        record: action.record,
        candidate: action.record.progress,
        baseRevision: action.record.revision,
        sourceRange: null,
        error: '',
      };
    case 'edited':
      return {
        ...editor,
        candidate: action.candidate,
        editRevision: editor.editRevision + 1,
        sourceRange: null,
        error: '',
      };
    case 'drafted':
      if (action.expectedEditRevision !== editor.editRevision) {
        return {
          ...editor,
          error: 'Your progress note changed while the draft was being created. The draft was not applied.',
        };
      }
      return {
        ...editor,
        candidate: action.draft.progress,
        baseRevision: action.draft.revision,
        editRevision: editor.editRevision + 1,
        sourceRange: {
          conversationId: action.conversationId,
          startIndex: action.draft.start_index,
          endIndex: action.draft.end_index,
          ...(action.draft.path_id ? { pathId: action.draft.path_id } : {}),
          ...(action.draft.session_revision ? { sessionRevision: action.draft.session_revision } : {}),
          ...(action.draft.message_ids ? { messageIds: action.draft.message_ids } : {}),
        },
        error: '',
      };
    case 'saved':
      return {
        ...editor,
        record: action.record,
        candidate: editor.editRevision === action.expectedEditRevision ? action.record.progress : editor.candidate,
        baseRevision: action.record.revision,
        editRevision:
          editor.editRevision === action.expectedEditRevision ? editor.editRevision + 1 : editor.editRevision,
        sourceRange: editor.editRevision === action.expectedEditRevision ? null : editor.sourceRange,
        error: '',
      };
    case 'failed':
      return { ...editor, error: action.message };
    case 'clearedError':
      return { ...editor, error: '' };
  }
}
