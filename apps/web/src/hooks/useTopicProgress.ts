import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  draftTopicProgress,
  getTopicProgress,
  saveTopicProgress,
  type TopicProgress,
  type TopicProgressDraftInput,
} from '../api/topicProgress';
import { aborted, errorText } from '../lib/errors';
import type { Activity } from '../state/activity';
import {
  emptyTopicProgressEditor,
  topicProgressEditorReducer,
  topicProgressIsDirty,
  type TopicProgressEditor,
} from '../state/topicProgress';
import type { useActivity } from './useActivity';

type ActivityApi = Pick<ReturnType<typeof useActivity>, 'begin' | 'end'>;

type Options = {
  topicId: string | null;
  conversationId: string | null;
  activity: Activity;
  activityApi: ActivityApi;
};

type DraftOptions = Omit<TopicProgressDraftInput, 'conversation_id' | 'expected_revision'>;

type Request = { controller: AbortController; topicId: string; conversationId?: string };

export function useTopicProgress({ topicId, conversationId, activity, activityApi }: Options) {
  const [storedEditor, setStoredEditor] = useState(() => emptyTopicProgressEditor(topicId ?? ''));
  const [loadingTarget, setLoadingTarget] = useState('');
  const [reloadVersion, setReloadVersion] = useState(0);
  const currentEditor =
    storedEditor.topicId === (topicId ?? '') ? storedEditor : emptyTopicProgressEditor(topicId ?? '');
  const targetRef = useRef(topicId ?? '');
  const conversationRef = useRef(conversationId ?? '');
  const editorRef = useRef(currentEditor);
  const loadRequest = useRef<Request | null>(null);
  const saveRequest = useRef<Request | null>(null);
  const draftRequest = useRef<Request | null>(null);

  useLayoutEffect(() => {
    targetRef.current = topicId ?? '';
    conversationRef.current = conversationId ?? '';
    editorRef.current = currentEditor;
  }, [conversationId, currentEditor, topicId]);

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
    setLoadingTarget(requestTarget);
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
        setLoadingTarget((current) => (current === requestTarget ? '' : current));
      });

    return () => {
      controller.abort();
      if (loadRequest.current === request) loadRequest.current = null;
      if (saveRequest.current?.topicId === requestTarget) saveRequest.current.controller.abort();
      if (draftRequest.current?.topicId === requestTarget) draftRequest.current.controller.abort();
    };
  }, [apply, reloadVersion, topicId]);

  useEffect(() => {
    const request = draftRequest.current;
    if (request && request.conversationId !== (conversationId ?? '')) request.controller.abort();
  }, [conversationId]);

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
      setLoadingTarget(requestTarget);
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
        setLoadingTarget((current) => (current === requestTarget ? '' : current));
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
      const snapshot = editorRef.current;
      if (
        !requestTarget ||
        !requestConversation ||
        snapshot.topicId !== requestTarget ||
        !snapshot.record ||
        draftRequest.current ||
        !activityApi.begin('generateProgress')
      ) {
        return;
      }
      const controller = new AbortController();
      const request: Request = { controller, topicId: requestTarget, conversationId: requestConversation };
      draftRequest.current = request;
      apply(requestTarget, { type: 'clearedError' });
      try {
        const result = await draftTopicProgress(
          requestTarget,
          {
            ...options,
            conversation_id: requestConversation,
            expected_revision: snapshot.baseRevision,
          },
          controller.signal,
        );
        if (
          !controller.signal.aborted &&
          targetRef.current === requestTarget &&
          conversationRef.current === requestConversation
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
  const loading = !!topicId && loadingTarget === topicId;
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
