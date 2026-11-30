import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  draftTopicProgress,
  getTopicProgress,
  saveTopicProgress,
  type TopicProgressDraftInput,
} from '../api/topicProgress';
import { aborted, errorText } from '../lib/errors';
import type { Activity } from '../state/activity';
import type { MessageVersioning } from '../state/messageReprocessing';
import { emptyTopicProgressEditor, topicProgressEditorReducer, topicProgressIsDirty } from '../state/topicProgress';
import type { useActivity } from './useActivity';

type ActivityApi = Pick<ReturnType<typeof useActivity>, 'begin' | 'end'>;

type Options = {
  topicId: string | null;
  conversationId: string | null;
  activity: Activity;
  activityApi: ActivityApi;
  selection?: MessageVersioning;
};

type DraftOptions = {
  startIndex: number;
  endIndex: number;
  model: string;
  contextLimit: number;
  think: TopicProgressDraftInput['think'];
  pathId?: string;
  sessionRevision?: string;
  messageIds?: string[];
};

type Request = { controller: AbortController; topicId: string; conversationId?: string; selectionKey?: string };

function selectionKey(selection: MessageVersioning | undefined): string {
  return selection ? `${selection.active_path_id}:${selection.session_revision}` : '';
}

export function useTopicProgress({ topicId, conversationId, activity, activityApi, selection }: Options) {
  const [storedEditor, setStoredEditor] = useState(() => emptyTopicProgressEditor(topicId ?? ''));
  const currentEditor =
    storedEditor.topicId === (topicId ?? '') ? storedEditor : emptyTopicProgressEditor(topicId ?? '');
  const targetRef = useRef(topicId ?? '');
  const conversationRef = useRef(conversationId ?? '');
  const selectionRef = useRef(selection);
  const currentSelectionKey = selectionKey(selection);
  const editorRef = useRef(currentEditor);
  const loadRequest = useRef<Request | null>(null);
  const saveRequest = useRef<Request | null>(null);
  const draftRequest = useRef<Request | null>(null);

  useLayoutEffect(() => {
    targetRef.current = topicId ?? '';
    conversationRef.current = conversationId ?? '';
    selectionRef.current = selection;
    editorRef.current = currentEditor;
  }, [conversationId, currentEditor, selection, topicId]);

  const apply = useCallback((requestTarget: string, action: Parameters<typeof topicProgressEditorReducer>[1]) => {
    if (!requestTarget || targetRef.current !== requestTarget) return;
    setStoredEditor((previous) => {
      const editor = previous.topicId === requestTarget ? previous : emptyTopicProgressEditor(requestTarget);
      return topicProgressEditorReducer(editor, action);
    });
  }, []);

  useEffect(() => {
    if (!topicId) return;
    const requestTarget = topicId;
    const controller = new AbortController();
    const request = { controller, topicId: requestTarget };
    loadRequest.current = request;
    void getTopicProgress(requestTarget, controller.signal)
      .then((record) => {
        if (!controller.signal.aborted && targetRef.current === requestTarget) {
          apply(requestTarget, { type: 'loaded', record });
        }
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted && targetRef.current === requestTarget && !aborted(error)) {
          apply(requestTarget, { type: 'failed', message: errorText(error) });
        }
      })
      .finally(() => {
        if (loadRequest.current === request) loadRequest.current = null;
      });

    return () => {
      controller.abort();
      if (loadRequest.current === request) loadRequest.current = null;
      if (loadRequest.current?.topicId === requestTarget) loadRequest.current.controller.abort();
      if (saveRequest.current?.topicId === requestTarget) saveRequest.current.controller.abort();
      if (draftRequest.current?.topicId === requestTarget) draftRequest.current.controller.abort();
    };
  }, [apply, topicId]);

  useEffect(() => {
    const request = draftRequest.current;
    if (
      request &&
      (request.conversationId !== (conversationId ?? '') || request.selectionKey !== currentSelectionKey)
    ) {
      request.controller.abort();
    }
  }, [conversationId, currentSelectionKey]);

  useEffect(
    () => () => {
      loadRequest.current?.controller.abort();
      saveRequest.current?.controller.abort();
      draftRequest.current?.controller.abort();
    },
    [],
  );

  const edit = useCallback(
    (candidate: string) => {
      if (topicId) apply(topicId, { type: 'edited', candidate });
    },
    [apply, topicId],
  );

  const refresh = useCallback(
    async (options: { discardCandidate?: boolean } = {}) => {
      const requestTarget = topicId;
      if (!requestTarget || loadRequest.current || !activityApi.begin('refreshProgress')) return;
      const controller = new AbortController();
      const request = { controller, topicId: requestTarget };
      loadRequest.current = request;
      apply(requestTarget, { type: 'clearedError' });
      try {
        const record = await getTopicProgress(requestTarget, controller.signal);
        if (!controller.signal.aborted && targetRef.current === requestTarget) {
          apply(requestTarget, {
            type: 'refreshed',
            record,
            discardCandidate: options.discardCandidate === true,
          });
        }
      } catch (error) {
        if (!controller.signal.aborted && targetRef.current === requestTarget && !aborted(error)) {
          apply(requestTarget, { type: 'failed', message: errorText(error) });
        }
      } finally {
        if (loadRequest.current === request) loadRequest.current = null;
        activityApi.end();
      }
    },
    [activityApi, apply, topicId],
  );

  const save = useCallback(async () => {
    const requestTarget = topicId;
    const snapshot = editorRef.current;
    if (
      !requestTarget ||
      snapshot.topicId !== requestTarget ||
      !snapshot.record ||
      !topicProgressIsDirty(snapshot) ||
      saveRequest.current ||
      !activityApi.begin('saveProgress')
    ) {
      return;
    }
    draftRequest.current?.controller.abort();
    const controller = new AbortController();
    const request = { controller, topicId: requestTarget };
    saveRequest.current = request;
    try {
      const record = await saveTopicProgress(
        requestTarget,
        { expected_revision: snapshot.baseRevision, progress: snapshot.candidate },
        controller.signal,
      );
      if (!controller.signal.aborted && targetRef.current === requestTarget) {
        apply(requestTarget, {
          type: 'saved',
          record,
          expectedEditRevision: snapshot.editRevision,
        });
      }
    } catch (error) {
      if (!controller.signal.aborted && targetRef.current === requestTarget && !aborted(error)) {
        apply(requestTarget, { type: 'failed', message: errorText(error) });
      }
    } finally {
      if (saveRequest.current === request) saveRequest.current = null;
      activityApi.end();
    }
  }, [activityApi, apply, topicId]);

  const draft = useCallback(
    async (options: DraftOptions) => {
      const requestTarget = topicId;
      const requestConversation = conversationId;
      const currentSelection = selectionRef.current;
      const capturedSelectionKey = selectionKey(currentSelection);
      const snapshot = editorRef.current;
      if (
        !requestTarget ||
        !requestConversation ||
        snapshot.topicId !== requestTarget ||
        !snapshot.record ||
        draftRequest.current
      ) {
        return;
      }
      if (
        currentSelection &&
        (options.pathId !== currentSelection.active_path_id ||
          options.sessionRevision !== currentSelection.session_revision ||
          options.messageIds === undefined)
      ) {
        apply(requestTarget, { type: 'failed', message: 'The selected conversation path changed. Refresh and retry.' });
        return;
      }
      if (
        currentSelection &&
        JSON.stringify(options.messageIds) !==
          JSON.stringify(
            currentSelection.paths
              .find((path) => path.id === options.pathId)
              ?.message_ids.slice(options.startIndex, options.endIndex),
          )
      ) {
        apply(requestTarget, { type: 'failed', message: 'The selected progress range changed. Refresh and retry.' });
        return;
      }
      if (!activityApi.begin('generateProgress')) return;
      const controller = new AbortController();
      const request: Request = {
        controller,
        topicId: requestTarget,
        conversationId: requestConversation,
        selectionKey: capturedSelectionKey,
      };
      draftRequest.current = request;
      apply(requestTarget, { type: 'clearedError' });
      try {
        const result = await draftTopicProgress(
          requestTarget,
          {
            conversation_id: requestConversation,
            expected_revision: snapshot.baseRevision,
            start_index: options.startIndex,
            end_index: options.endIndex,
            model: options.model,
            context_limit: options.contextLimit,
            think: options.think,
            ...(options.pathId !== undefined ? { path_id: options.pathId } : {}),
            ...(options.sessionRevision !== undefined ? { session_revision: options.sessionRevision } : {}),
            ...(options.messageIds !== undefined ? { message_ids: options.messageIds } : {}),
          },
          controller.signal,
        );
        if (
          !controller.signal.aborted &&
          targetRef.current === requestTarget &&
          conversationRef.current === requestConversation &&
          selectionKey(selectionRef.current) === capturedSelectionKey
        ) {
          apply(requestTarget, {
            type: 'drafted',
            draft: result,
            conversationId: requestConversation,
            expectedEditRevision: snapshot.editRevision,
          });
        }
      } catch (error) {
        if (
          !controller.signal.aborted &&
          targetRef.current === requestTarget &&
          conversationRef.current === requestConversation &&
          selectionKey(selectionRef.current) === capturedSelectionKey &&
          !aborted(error)
        ) {
          apply(requestTarget, { type: 'failed', message: errorText(error) });
        }
      } finally {
        if (draftRequest.current === request) draftRequest.current = null;
        activityApi.end();
      }
    },
    [activityApi, apply, conversationId, topicId],
  );

  const cancelDraft = useCallback(() => draftRequest.current?.controller.abort(), []);
  const editor = currentEditor;
  const loading = !!topicId && ((!editor.record && !editor.error) || activity === 'refreshingProgress');
  return {
    record: editor.record,
    candidate: editor.candidate,
    baseRevision: editor.baseRevision,
    sourceRange: editor.sourceRange,
    dirty: topicProgressIsDirty(editor),
    loading,
    saving: activity === 'savingProgress',
    drafting: activity === 'generatingProgress',
    error: editor.error,
    edit,
    refresh,
    save,
    draft,
    cancelDraft,
  };
}
