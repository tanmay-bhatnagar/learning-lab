import { useCallback, useEffect, useRef, useState } from 'react';
import { stream } from '../api/client';
import { conversationChatPath } from '../api/urls';
import type { Model, Settings } from '../api/types';
import { chatRequest } from '../modelControls';
import { foldEvidenceSearchProgress, type EvidenceSearchProgress } from '../domain/evidenceSearch';
import { aborted, errorText } from '../lib/errors';
import { applyStreamEvent, failTurn, rejectTurn, startTurn } from '../state/chatStream';
import type { TopicSession } from './useTopicSession';
import type { useActivity } from './useActivity';

type ActivityApi = Pick<ReturnType<typeof useActivity>, 'begin' | 'end'>;

export function useChat(
  topic: string,
  conversation: string,
  settings: Settings,
  models: Model[],
  thinking: Record<string, boolean | string>,
  selected: string[],
  topicReady: boolean,
  session: TopicSession,
  setError: (message: string) => void,
  activityApi: ActivityApi,
  onTurnStart: () => void,
) {
  const [extraSearchChoice, setExtraSearchChoice] = useState<{ scope: string; enabled: boolean }>({
    scope: '',
    enabled: false,
  });
  const scope = `${topic}\u0000${conversation}`;
  const eligibleForExtraSearch = selected.some((id) =>
    session.files.some((file) => file.id === id && file.status === 'ready' && file.index_status === 'ready'),
  );

  if (extraSearchChoice.scope !== scope || (extraSearchChoice.enabled && !eligibleForExtraSearch)) {
    setExtraSearchChoice({ scope, enabled: false });
  }

  const extraSearch = extraSearchChoice.scope === scope && extraSearchChoice.enabled && eligibleForExtraSearch;
  const [searchProgressState, setSearchProgressState] = useState<{
    scope: string;
    progress: EvidenceSearchProgress | null;
  }>({ scope: '', progress: null });
  const searchProgress = searchProgressState.scope === scope ? searchProgressState.progress : null;

  const setExtraSearchEnabled = useCallback(
    (enabled: boolean) => setExtraSearchChoice({ scope, enabled: enabled && eligibleForExtraSearch }),
    [scope, eligibleForExtraSearch],
  );

  const streamController = useRef<AbortController | null>(null);
  const streamSettled = useRef<Promise<void> | null>(null);
  const resolveStream = useRef<(() => void) | null>(null);
  const mounted = useRef(true);
  const topicRef = useRef(topic);
  const conversationRef = useRef(conversation);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      streamController.current?.abort();
    };
  }, []);

  useEffect(() => {
    topicRef.current = topic;
    conversationRef.current = conversation;
    streamController.current?.abort();
  }, [topic, conversation]);

  const stop = useCallback(() => {
    streamController.current?.abort();
    return streamSettled.current ?? Promise.resolve();
  }, []);

  const send = useCallback(
    async (event: React.FormEvent) => {
      event.preventDefault();
      const activeModel = models.find((model) => model.id === settings.model);
      const input = session.input.trim();
      if (!input || !topic || !activeModel || !topicReady || !activityApi.begin('send')) return;

      const message = input;
      const originalDraft = session.input;
      const canonicalVersioning = session.versioning;
      let accepted = false;
      const controller = new AbortController();
      streamController.current = controller;
      streamSettled.current = new Promise<void>((resolve) => {
        resolveStream.current = resolve;
      });
      const target = topic;
      const targetConversation = conversation;
      setError('');
      session.dispatch({ type: 'inputChanged', value: '' });
      onTurnStart();
      session.dispatch({ type: 'messagesChanged', value: (previous) => startTurn(previous, message) });

      try {
        const request = chatRequest(settings, activeModel, thinking, message, selected, extraSearch);
        await stream(
          conversationChatPath(target, targetConversation),
          canonicalVersioning
            ? {
                ...request,
                path_id: canonicalVersioning.active_path_id,
                session_revision: canonicalVersioning.session_revision,
              }
            : request,
          controller.signal,
          (event) => {
            if (topicRef.current !== target || conversationRef.current !== targetConversation) return;
            setSearchProgressState((current) => ({
              scope: `${target}\u0000${targetConversation}`,
              progress: foldEvidenceSearchProgress(
                current.scope === `${target}\u0000${targetConversation}` ? current.progress : null,
                event,
              ),
            }));
            if (event.type === 'done') session.dispatch({ type: 'contextChanged', context: event.context || {} });
            session.dispatch({
              type: 'messagesChanged',
              value: (previous) => applyStreamEvent(previous, event),
            });
          },
          () => {
            accepted = true;
            if (topicRef.current === target && conversationRef.current === targetConversation) {
              setExtraSearchChoice({ scope: `${target}\u0000${targetConversation}`, enabled: false });
            }
          },
        );
      } catch (e) {
        if (topicRef.current !== target || conversationRef.current !== targetConversation) return;
        const stopRequested = aborted(e);
        if (!accepted) {
          if (controller.signal.aborted) {
            setError(
              'Response stopped before confirmation. Your message may have been saved; reload history to check.',
            );
            session.dispatch({
              type: 'messagesChanged',
              value: (previous) => failTurn(previous, true).messages,
            });
            return;
          }
          session.dispatch({ type: 'inputChanged', value: originalDraft });
          session.dispatch({ type: 'messagesChanged', value: rejectTurn });
          setError(errorText(e));
          return;
        }
        setError(
          stopRequested
            ? 'Response stopped. Partial text is shown below; reload history to confirm what was saved.'
            : errorText(e),
        );
        session.dispatch({
          type: 'messagesChanged',
          value: (previous) => failTurn(previous, stopRequested).messages,
        });
      } finally {
        setSearchProgressState((current) =>
          current.scope === `${target}\u0000${targetConversation}` ? { ...current, progress: null } : current,
        );
        if (
          canonicalVersioning &&
          mounted.current &&
          topicRef.current === target &&
          conversationRef.current === targetConversation
        ) {
          await session.refreshCanonicalHistory();
        }
        if (streamController.current === controller) {
          streamController.current = null;
          resolveStream.current?.();
          resolveStream.current = null;
          streamSettled.current = null;
        }
        activityApi.end();
      }
    },
    [
      topic,
      conversation,
      settings,
      models,
      thinking,
      selected,
      topicReady,
      session,
      setError,
      activityApi,
      onTurnStart,
      extraSearch,
    ],
  );

  return {
    send,
    stop,
    extraSearch,
    extraSearchAvailable: eligibleForExtraSearch,
    setExtraSearchEnabled,
    searchProgress,
  };
}
