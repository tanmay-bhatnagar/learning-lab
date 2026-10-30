import { useCallback, useEffect, useRef, useState } from 'react';
import { api, json } from '../api/client';
import { topicSchema, type LabFile, type Model } from '../api/types';
import { thinkingValue } from '../modelControls';
import { canSaveLearningGoal } from '../learningGoal';
import { errorText } from '../lib/errors';
import { isBusy } from '../state/activity';
import { useActivity } from './useActivity';
import { useBootstrap } from './useBootstrap';
import { useChat } from './useChat';
import { useFilePreview } from './useFilePreview';
import { useSettings } from './useSettings';
import { useThinkingPrefs } from './useThinkingPrefs';
import { useTopicSession } from './useTopicSession';
import { useUploads } from './useUploads';
import { useDocumentMap } from './useDocumentMap';
import { useSectionSummary } from './useSectionSummary';
import { useProficiency } from './useProficiency';
import { useLearnerContext } from './useLearnerContext';
import { useFocusedAssessment } from './useFocusedAssessment';
import { usePrerequisiteImport } from './usePrerequisiteImport';
import { usePrerequisites } from './usePrerequisites';
import { useTopicProgress } from './useTopicProgress';
import { useMessageReprocessing } from './useMessageReprocessing';
import { cvOriginalUrl } from '../api/profile';
import { adaptProficiencyEntries } from '../domain/proficiency';
import { useSidebarDefault, useTopicSidebarClose, useWindowDragGuards } from './useWindowEffects';

export function useAppState() {
  const [page, setPage] = useState<'workspace' | 'settings' | 'proficiency'>('workspace');
  const [tab, setTab] = useState<'chat' | 'files' | 'trace' | 'map' | 'progress'>('chat');
  const [newTopic, setNewTopic] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [preview, setPreview] = useState<LabFile | null>(null);
  const [previewTab, setPreviewTab] = useState<'markdown' | 'original'>('markdown');
  const [follow, setFollow] = useState(true);
  const followLatest = useCallback(() => setFollow(true), []);
  const bottom = useRef<HTMLDivElement>(null);

  const activityApi = useActivity();
  const bootstrap = useBootstrap();
  const proficiency = useProficiency(bootstrap.parser);
  const topicRef = useRef(bootstrap.topic);
  useEffect(() => {
    topicRef.current = bootstrap.topic;
  }, [bootstrap.topic]);

  const session = useTopicSession(bootstrap.topic, bootstrap.setError, activityApi.activity, activityApi);
  const learnerContext = useLearnerContext({
    topicId: bootstrap.topic && session.topicReady && !session.conversationPending ? bootstrap.topic : null,
    conversationId: bootstrap.topic && session.topicReady && !session.conversationPending ? session.conversation : null,
    activity: activityApi.activity,
    activityApi,
  });
  const topicProgress = useTopicProgress({
    topicId: bootstrap.topic && session.topicReady ? bootstrap.topic : null,
    conversationId: session.topicReady && !session.conversationPending ? session.conversation : null,
    selection: session.versioning,
    activity: activityApi.activity,
    activityApi,
  });
  const documentMap = useDocumentMap(
    bootstrap.topic,
    session.files,
    tab === 'map' && page === 'workspace' && session.topicReady,
    activityApi.activity,
    activityApi,
  );
  const { thinking, setThink, storageError } = useThinkingPrefs();
  const activeModel = bootstrap.models.find((m) => m.id === bootstrap.settings.model);

  const chat = useChat(
    bootstrap.topic,
    session.conversation,
    bootstrap.settings,
    bootstrap.models,
    thinking,
    session.selected,
    session.topicReady,
    session,
    bootstrap.setError,
    activityApi,
    followLatest,
  );
  const reprocessing = useMessageReprocessing(
    bootstrap.topic,
    session.conversation,
    bootstrap.settings,
    bootstrap.models,
    thinking,
    activityApi.activity,
    session,
    bootstrap.setError,
    activityApi,
  );
  const stopChat = chat.stop;
  const stopReprocessing = reprocessing.stop;
  const isReprocessing = reprocessing.isGenerating;
  const stop = useCallback(
    () => (isReprocessing ? stopReprocessing() : stopChat()),
    [isReprocessing, stopReprocessing, stopChat],
  );

  const uploads = useUploads(bootstrap.topic, topicRef, activityApi.activity, session.topicReady, activityApi);

  const settingsUi = useSettings(
    bootstrap.settings,
    bootstrap.setSettings,
    bootstrap.setParser,
    bootstrap.models,
    (context) => session.dispatch({ type: 'contextChanged', context }),
    bootstrap.setError,
    activityApi.activity,
    activityApi,
    bootstrap.settingsReady,
  );

  const previewState = useFilePreview(bootstrap.topic, preview, previewTab);
  const { sidebar, setSidebar } = useSidebarDefault();
  useWindowDragGuards(uploads.setDragging, uploads.dragDepthRef);
  const closeSidebarOnMobile = useTopicSidebarClose(setSidebar);

  const sending = activityApi.activity === 'sending';
  const busy = isBusy(activityApi.activity);

  useEffect(() => {
    if (follow) bottom.current?.scrollIntoView({ behavior: sending ? 'instant' : 'smooth', block: 'end' });
  }, [session.messages, sending, follow]);

  useEffect(() => {
    const stopChat = chat.stop;
    const stopReprocessing = reprocessing.stop;
    const dispose = uploads.dispose;
    return () => {
      stopChat();
      stopReprocessing();
      dispose();
    };
  }, [chat.stop, reprocessing.stop, uploads.dispose]);

  const activeTopic = bootstrap.topics.find((t) => t.id === bootstrap.topic);
  const draftModel = bootstrap.models.find((m) => m.id === (settingsUi.switching || settingsUi.draft.model));
  const goalSavable = canSaveLearningGoal({
    hasTopic: !!bootstrap.topic,
    topicReady: session.topicReady,
    busy,
    draft: session.goalDraft,
    saved: session.learningGoal,
  });

  const thinkValue = (model: Model | undefined = activeModel) => thinkingValue(model, thinking);
  const sectionSummary = useSectionSummary({
    topic: bootstrap.topic,
    fileId: documentMap.fileId,
    map: documentMap.state.response?.map ?? null,
    conversationId: session.conversation,
    conversationTitle: session.conversations.find((item) => item.id === session.conversation)?.title ?? 'Default',
    model: activeModel,
    contextLimit: bootstrap.settings.context_limit,
    think: thinkValue(activeModel),
    activity: activityApi.activity,
    activityApi,
    selection: session.versioning,
    reloadMap: documentMap.reload,
    onImported: (destination, result) => {
      if (session.conversation === destination) {
        session.adoptConversationHistory(bootstrap.topic, destination, result.messages, result.context ?? {}, result);
      }
    },
  });
  const selectedCvId = proficiency.profile?.active_cv_id ?? null;
  const selectedCv = proficiency.profile?.cvs.find((cv) => cv.id === selectedCvId);
  const activeCvHash =
    selectedCv && !selectedCv.revoked && selectedCv.status === 'ready' ? selectedCv.extracted_sha256 : null;
  const modelThink = thinkValue(activeModel);
  const prerequisiteThink =
    typeof modelThink === 'boolean' || modelThink === 'low' || modelThink === 'medium' || modelThink === 'high'
      ? modelThink
      : undefined;
  const prerequisites = usePrerequisites({
    topicId: bootstrap.topic,
    fileId: documentMap.fileId,
    sectionId: sectionSummary.sectionId,
    mapRevision: documentMap.state.response?.map?.revision ?? '',
    mapReady: documentMap.state.response?.status === 'ready',
    activeCvId: activeCvHash ? selectedCvId : null,
    activeCvHash,
    modelId: activeModel?.id,
    contextLimit: bootstrap.settings.context_limit,
    think: prerequisiteThink,
    defaultGoal: session.learningGoal,
    activity: activityApi.activity,
    activityApi,
    refreshProficiency: proficiency.refreshProficiency,
  });
  const focusedAssessment = useFocusedAssessment(
    bootstrap.topic,
    learnerContext.preference?.active_assessment ?? null,
    prerequisites.assessmentStaleReason ? null : prerequisites.assessment,
  );
  const currentConversationTitle =
    session.conversations.find((item) => item.id === session.conversation)?.title ?? 'Default';
  const prerequisiteImport = usePrerequisiteImport({
    topicId: bootstrap.topic,
    conversationId: session.topicReady && !session.conversationPending ? session.conversation : '',
    conversationTitle: currentConversationTitle,
    assessment: prerequisites.assessment,
    assessmentStaleReason: prerequisites.assessmentStaleReason,
    sectionTitle: sectionSummary.section?.title ?? '',
    preference: learnerContext.preference,
    preferenceLoading: learnerContext.loading,
    preferenceError: learnerContext.error,
    activity: activityApi.activity,
    activityApi,
    selection: session.versioning,
    onImported: (topicId, result) => {
      session.adoptConversationHistory(topicId, result.conversation_id, result.messages, result.context ?? {}, result);
      learnerContext.reload();
    },
  });

  const createTopic = async (event: React.FormEvent) => {
    event.preventDefault();
    if (newTopic === null || !newTopic.trim() || creating) return;
    setCreating(true);
    bootstrap.setError('');
    try {
      const created = await api('/topics', topicSchema, json({ name: newTopic.trim() }));
      bootstrap.setTopics((previous) => [...previous, created]);
      setPreview(null);
      bootstrap.setTopic(created.id);
      setNewTopic(null);
      setPage('workspace');
    } catch (e) {
      bootstrap.setError(errorText(e));
    } finally {
      setCreating(false);
    }
  };

  const upload = (list: FileList | File[] | null) =>
    void uploads.upload(list, bootstrap.parser, bootstrap.setError, session.appendFile);

  const selectTopic = async (id: string) => {
    await reprocessing.stop();
    await chat.stop();
    await sectionSummary.stop();
    setPreview(null);
    bootstrap.setTopic(id);
  };

  const selectConversation = async (id: string) => {
    await reprocessing.stop();
    await chat.stop();
    session.selectConversation(id);
  };

  const createConversation = async (title: string) => {
    await reprocessing.stop();
    await chat.stop();
    await session.createConversation(title);
  };

  const reloadTopic = () => {
    setPreview(null);
    session.reload();
  };

  const runProfileActivity = async (
    operation: 'saveProficiency' | 'manageCv' | 'refreshProficiency',
    action: () => Promise<void>,
  ) => {
    if (!activityApi.begin(operation)) throw new Error('Finish the current action before changing My proficiency.');
    try {
      await action();
    } finally {
      activityApi.end();
    }
  };

  const proficiencyEntries = adaptProficiencyEntries(proficiency.proficiency?.entries ?? []);
  const proficiencyCvs = (proficiency.profile?.cvs ?? []).map((cv) => ({
    id: cv.id,
    originalName: cv.original_name,
    originalUrl: cvOriginalUrl(cv.id),
    status: cv.revoked ? ('revoked' as const) : cv.status,
    extractedText: proficiency.cvText?.id === cv.id ? proficiency.cvText.text : '',
    extractionDiagnostics: cv.extraction_diagnostics.findings,
  }));

  return {
    page,
    setPage,
    tab,
    setTab,
    sidebar,
    setSidebar,
    closeSidebarOnMobile,
    newTopic,
    setNewTopic,
    creating,
    preview,
    setPreview,
    previewTab,
    setPreviewTab,
    follow,
    setFollow,
    bottom,
    bootstrap,
    session,
    documentMap,
    sectionSummary,
    prerequisites,
    focusedAssessment,
    prerequisiteImport,
    proficiency,
    learnerContext,
    topicProgress,
    proficiencyEntries,
    proficiencyCvs,
    runProfileActivity,
    chat,
    reprocessing,
    uploads,
    settingsUi,
    previewState,
    storageError,
    activity: activityApi.activity,
    busy,
    sending,
    activeTopic,
    activeModel,
    draftModel,
    uploadBlocked: uploads.uploadBlocked,
    goalSavable,
    thinkValue,
    setThink: (value: boolean | string, modelId = bootstrap.settings.model) => setThink(value, modelId),
    createTopic,
    saveLearningGoal: session.saveLearningGoal,
    send: chat.send,
    stop,
    extraSearch: chat.extraSearch,
    extraSearchAvailable: chat.extraSearchAvailable,
    setExtraSearchEnabled: chat.setExtraSearchEnabled,
    searchProgress: chat.searchProgress,
    upload,
    refreshFiles: session.refreshFiles,
    selectTopic,
    selectConversation,
    createConversation,
    reloadTopic,
  };
}
