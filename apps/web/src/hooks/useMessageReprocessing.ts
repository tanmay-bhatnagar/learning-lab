import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { StreamEvent, Model, Settings } from '../api/types';
import { reprocessChat } from '../api/reprocess';
import { conversationReprocessPath } from '../api/urls';
import type { MessageReprocessDraft } from '../components/MessageReprocessEditor';
import { errorText } from '../lib/errors';
import { thinkingValue } from '../modelControls';
import type { Activity } from '../state/activity';
import { isReprocessableQuestion } from '../state/messageReprocessing';
import type { TopicSession } from './useTopicSession';
import type { useActivity } from './useActivity';

type ActivityApi = Pick<ReturnType<typeof useActivity>, 'begin' | 'end'>;

type ActiveRequest = {
  id: string;
  scope: string;
  controller: AbortController;
  settled: Promise<void>;
  resolve: () => void;
};

type EventState = { scope: string; questionId: string; events: StreamEvent[] };

export function useMessageReprocessing(
  topic: string,
  conversation: string,
  settings: Settings,
  models: Model[],
  thinking: Record<string, boolean | string>,
  activity: Activity,
  session: TopicSession,
  setError: (message: string) => void,
  activityApi: ActivityApi,
) {
  const scope = `${topic}\u0000${conversation}`;
  const scopeRef = useRef(scope);
  const mounted = useRef(true);
  const activeRequest = useRef<ActiveRequest | null>(null);
  const [requestState, setRequestState] = useState<{ id: string; scope: string } | null>(null);
  const [eventState, setEventState] = useState<EventState>({ scope: '', questionId: '', events: [] });
  const events = eventState.scope === scope ? eventState.events : [];
  const candidateQuestionId = eventState.scope === scope ? eventState.questionId : null;
  const isGenerating = Boolean(requestState?.scope === scope && activity === 'sending');

  useLayoutEffect(() => {
    scopeRef.current = scope;
  }, [scope]);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (activeRequest.current?.scope === scope) activeRequest.current.controller.abort();
    };
  }, [scope]);

  const generate = useCallback(
    async (targetMessageId: string, draft: MessageReprocessDraft): Promise<boolean> => {
      const versioning = session.versioning;
      const activeModel = models.find((candidate) => candidate.id === settings.model);
      if (
        activeRequest.current ||
        !topic ||
        !session.topicReady ||
        !versioning ||
        !session.messages.some(
          (message) => isReprocessableQuestion(message, versioning) && message.id === targetMessageId,
        ) ||
        !activeModel ||
        !draft.question.trim() ||
        !activityApi.begin('send')
      )
        return false;

      const requestId = crypto.randomUUID();
      const controller = new AbortController();
      let resolve!: () => void;
      const settled = new Promise<void>((done) => {
        resolve = done;
      });
      const request: ActiveRequest = { id: requestId, scope, controller, settled, resolve };
      activeRequest.current = request;
      setRequestState({ id: requestId, scope });
      setEventState({ scope, questionId: targetMessageId, events: [] });

      let shouldRefresh = false;
      let refreshed = false;
      let completed = false;
      try {
        shouldRefresh = true;
        await reprocessChat(
          conversationReprocessPath(topic, conversation),
          {
            request_id: requestId,
            target_message_id: targetMessageId,
            path_id: versioning.active_path_id,
            session_revision: versioning.session_revision,
            question: draft.question,
            file_ids: [...draft.file_ids],
            model: settings.model,
            think: thinkingValue(activeModel, thinking),
            context_limit: settings.context_limit,
            extra_search: draft.extra_search,
          },
          controller.signal,
          (event) => {
            if (!mounted.current || scopeRef.current !== scope || activeRequest.current?.id !== requestId) return;
            if (event.type === 'done') completed = true;
            setEventState((current) => ({
              scope,
              questionId: targetMessageId,
              events: [...(current.scope === scope ? current.events : []), event],
            }));
          },
        );
      } catch (error) {
        if (mounted.current && scopeRef.current === scope && activeRequest.current?.id === requestId) {
          setError(controller.signal.aborted ? 'Response stopped. Checking saved answer versions.' : errorText(error));
        }
      } finally {
        if (shouldRefresh && mounted.current && scopeRef.current === scope) {
          refreshed = await session.refreshCanonicalHistory();
        }
        if (mounted.current && refreshed && scopeRef.current === scope) {
          setEventState({ scope, questionId: '', events: [] });
          if (controller.signal.aborted) setError('Response stopped. Saved answer versions refreshed.');
        }
        if (activeRequest.current?.id === requestId) activeRequest.current = null;
        if (mounted.current) setRequestState((current) => (current?.id === requestId ? null : current));
        activityApi.end();
        resolve();
      }
      return completed && refreshed;
    },
    [topic, conversation, settings, models, thinking, session, activityApi, setError, scope],
  );

  const stop = useCallback(() => {
    const request = activeRequest.current;
    if (!request || request.scope !== scope) return Promise.resolve();
    request.controller.abort();
    return request.settled;
  }, [scope]);

  const clearEvents = useCallback(() => {
    setEventState({ scope, questionId: '', events: [] });
  }, [scope]);

  return { generate, stop, events, isGenerating, candidateQuestionId, clearEvents };
}
