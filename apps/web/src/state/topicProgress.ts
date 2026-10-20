import type { TopicProgress, TopicProgressDraft } from '../api/topicProgress';

export type TopicProgressSourceRange = {
  conversationId: string;
  startIndex: number;
  endIndex: number;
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
  | { type: 'saved'; record: TopicProgress }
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

export function topicProgressEditorReducer(
  editor: TopicProgressEditor,
  action: TopicProgressEditorAction,
): TopicProgressEditor {
  switch (action.type) {
    case 'loaded':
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
        },
        error: '',
      };
    case 'saved':
      return {
        ...editor,
        record: action.record,
        candidate: action.record.progress,
        baseRevision: action.record.revision,
        editRevision: editor.editRevision + 1,
        sourceRange: null,
        error: '',
      };
    case 'failed':
      return { ...editor, error: action.message };
    case 'clearedError':
      return { ...editor, error: '' };
  }
}
