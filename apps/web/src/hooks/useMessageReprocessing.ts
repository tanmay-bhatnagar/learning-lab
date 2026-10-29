import { useCallback, useEffect, useRef, useState } from 'react';
import type { StreamEvent, Model, Settings } from '../api/types';
import { reprocessChat } from '../api/reprocess';
import { conversationPath } from '../api/urls';
import type { MessageReprocessDraft } from '../components/MessageReprocessEditor';
import { errorText } from '../lib/errors';
import { thinkingValue } from '../modelControls';
import type { Activity } from '../state/activity';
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

type EventState = { scope: string; events: StreamEvent[] };

function requestPath(topic: string, conversation: string): string {
  return `${conversationPath(topic, conversation)}/reprocess`;
}

function eligibleQuestion(session: TopicSession, targetMessageId: string): boolean {
  const versioning = session.versioning;
  if (!versioning || !session.topicReady) return false;
  const message = session.messages.find((candidate) => candidate.id === targetMessageId);
  const activePath = versioning.paths.find((path) => path.id === versioning.active_path_id);
  return Boolean(
    message &&
    message.role === 'user' &&
    !message.summary_import &&
    !message.prerequisite_import &&
    activePath?.message_ids.includes(targetMessageId),
  );
}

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
  scopeRef.current = scope;
  const activeRequest = useRef<ActiveRequest | null>(null);
  const [requestState, setRequestState] = useState<{ id: string; scope: string } | null>(null);
  const [eventState, setEventState] = useState<EventState>({ scope: '', events: [] });
  const events = eventState.scope === scope ? eventState.events : [];
  const ownedRequest = requestState?.scope === scope && activeRequest.current?.id === requestState.id;
  const isGenerating = Boolean(ownedRequest && activity === 'sending');

  useEffect(
    () => () => {
      if (activeRequest.current?.scope === scope) activeRequest.current.controller.abort();
    },
    [scope],
  );

  const generate = useCallback(
    async (targetMessageId: string, draft: MessageReprocessDraft) => {
      const versioning = session.versioning;
      const activeModel = models.find((candidate) => candidate.id === settings.model);
      if (
        activeRequest.current ||
        !topic ||
        !session.topicReady ||
        !versioning ||
        !eligibleQuestion(session, targetMessageId) ||
        !activeModel ||
        !draft.question.trim() ||
        !activityApi.begin('send')
      )
        return;

      const requestId = crypto.randomUUID();
      const controller = new AbortController();
      let resolve!: () => void;
      const settled = new Promise<void>((done) => {
        resolve = done;
      });
      const request: ActiveRequest = { id: requestId, scope, controller, settled, resolve };
      activeRequest.current = request;
      setRequestState({ id: requestId, scope });
      setEventState({ scope, events: [] });

      let shouldRefresh = false;
      try {
        shouldRefresh = true;
        await reprocessChat(
          requestPath(topic, conversation),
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
            if (scopeRef.current !== scope || activeRequest.current?.id !== requestId) return;
            setEventState((current) => ({
              scope,
              events: [...(current.scope === scope ? current.events : []), event],
            }));
          },
        );
      } catch (error) {
        if (scopeRef.current === scope && activeRequest.current?.id === requestId) {
          setError(controller.signal.aborted ? 'Response stopped. Checking saved answer versions.' : errorText(error));
        }
      } finally {
        let refreshed = false;
        if (shouldRefresh && scopeRef.current === scope) refreshed = await session.refreshCanonicalHistory();
        if (refreshed && scopeRef.current === scope) {
          setEventState({ scope, events: [] });
        }
        if (activeRequest.current?.id === requestId) activeRequest.current = null;
        setRequestState((current) => (current?.id === requestId ? null : current));
        activityApi.end();
        resolve();
      }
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
    setEventState({ scope, events: [] });
  }, [scope]);

  return { generate, stop, events, isGenerating, clearEvents };
}
