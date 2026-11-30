import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import {
  readPrerequisites,
  streamPrerequisites,
  type PrerequisiteAssessment,
  type PrerequisiteState,
} from '../src/api/prerequisites';
import { usePrerequisites } from '../src/hooks/usePrerequisites';
import { deferred, pendingUntilAborted } from './hookHarness';

vi.mock('../src/api/prerequisites', () => ({
  readPrerequisites: vi.fn(),
  streamPrerequisites: vi.fn(),
}));

const revision = 'a'.repeat(64);
const cvId = 'c'.repeat(32);
const completedAttempt = {
  id: 'attempt-1',
  assessment_id: 'assessment-1',
  topic_id: 'topic-a',
  file_id: 'file-a',
  map_revision: revision,
  section_id: 'section-a',
  status: 'completed' as const,
  started_at: '2026-10-13T10:00:00Z',
  finished_at: '2026-10-13T10:01:00Z',
  provenance: {
    prompt_version: 'section-prerequisites-v2',
    source_sha256: revision,
    runtime_policy_sha256: revision,
    cv_id: cvId,
    cv_text_sha256: revision,
    goal: 'Understand this section',
    model: 'local-model',
  },
  diagnostic: null,
};
const assessment: PrerequisiteAssessment = {
  attempt_id: completedAttempt.id,
  assessment_id: completedAttempt.assessment_id,
  topic_id: completedAttempt.topic_id,
  file_id: completedAttempt.file_id,
  map_revision: revision,
  section_id: completedAttempt.section_id,
  cv_id: cvId,
  cv_text_sha256: revision,
  source_sha256: revision,
  overview: 'A high-level outline of the prerequisites for this section.',
  requirements: [
    {
      requirement_id: `req-${'b'.repeat(24)}`,
      concept: 'Basic Python',
      reason: 'The section uses short programs to explain its method.',
      question: 'Are you already comfortable with Basic Python?',
      source_labels: ['S1'],
      cv_background: 'not_stated',
      cv_source_labels: [],
      cv_quote: '',
      comfort: null,
      comfort_status: 'pending',
    },
  ],
  sources: [{ label: 'S1', unit_id: 'unit-1', source_refs: ['doc:section-a'], pages: [2] }],
  finished_at: completedAttempt.finished_at,
};

function state(current: PrerequisiteAssessment | null, hasCv = true): PrerequisiteState {
  return {
    schema_version: 1,
    topic_id: 'topic-a',
    file_id: 'file-a',
    map_revision: revision,
    selected_cv: hasCv ? { id: cvId, original_name: 'CV.pdf', extracted_sha256: revision } : null,
    attempts: current ? [completedAttempt] : [],
    assessments: current ? [current] : [],
    current_assessment: current,
  };
}

const options = {
  topicId: 'topic-a',
  fileId: 'file-a',
  sectionId: 'section-a',
  mapRevision: revision,
  mapReady: true,
  activeCvId: cvId,
  activeCvHash: revision,
  modelId: 'local-model',
  contextLimit: 8192,
  think: false,
  defaultGoal: 'Understand this section',
  activity: 'idle' as const,
  activityApi: { begin: vi.fn(() => true), end: vi.fn() },
  refreshProficiency: vi.fn(async () => undefined),
};

type Options = Parameters<typeof usePrerequisites>[0];

describe('usePrerequisites', () => {
  afterEach(() => vi.resetAllMocks());

  test('loads matching saved assessment and never starts generation without the selected CV', async () => {
    vi.mocked(readPrerequisites).mockResolvedValue(state(null, false));
    const { result } = renderHook(() => usePrerequisites(options));
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => result.current.generate());

    expect(readPrerequisites).toHaveBeenCalledWith('topic-a', 'file-a', 'section-a', expect.any(AbortSignal));
    expect(result.current.blockedReason).toMatch(/CV/i);
    expect(streamPrerequisites).not.toHaveBeenCalled();
  });

  test('sends the captured section/model/goal and adopts only the reloaded completed assessment', async () => {
    vi.mocked(readPrerequisites).mockResolvedValueOnce(state(null)).mockResolvedValueOnce(state(assessment));
    vi.mocked(streamPrerequisites).mockImplementation(async (_topic, _file, _section, _input, _signal, onEvent) => {
      onEvent({ type: 'progress', attempt_id: completedAttempt.id, phase: 'generating' });
      onEvent({
        type: 'done',
        attempt_id: completedAttempt.id,
        assessment,
        proficiency_revision: 3,
        attempt: completedAttempt,
      });
    });
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result } = renderHook(() => usePrerequisites({ ...options, activityApi }));
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => result.current.generate());

    expect(streamPrerequisites).toHaveBeenCalledWith(
      'topic-a',
      'file-a',
      'section-a',
      { revision, model: 'local-model', context_limit: 8192, think: false, goal: 'Understand this section' },
      expect.any(AbortSignal),
      expect.any(Function),
    );
    expect(result.current.assessment).toEqual(assessment);
    expect(result.current.assessment?.requirements[0].comfort).toBeNull();
    expect(result.current.progress).not.toMatch(/Basic Python|model output/i);
    expect(activityApi.begin).toHaveBeenCalledWith('generatePrerequisites');
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('preserves the prior completed assessment when regeneration fails', async () => {
    vi.mocked(readPrerequisites).mockResolvedValue(state(assessment));
    vi.mocked(streamPrerequisites).mockRejectedValue(new Error('local model unavailable'));
    const { result } = renderHook(() => usePrerequisites(options));
    await waitFor(() => expect(result.current.assessment).toEqual(assessment));

    await act(async () => result.current.generate());

    expect(result.current.assessment).toEqual(assessment);
    expect(result.current.error).toMatch(/local model unavailable/i);
  });

  test('keeps an older completed result visible and labels it when the selected CV changes', async () => {
    vi.mocked(readPrerequisites).mockResolvedValue(state(assessment, false));
    const { result } = renderHook(() => usePrerequisites({ ...options, activeCvId: null, activeCvHash: null }));

    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(result.current.assessment).toEqual(assessment);
    expect(result.current.assessmentStaleReason).toMatch(/different CV/i);
  });

  test('does not reload saved state after an in-flight generation unmounts', async () => {
    vi.mocked(readPrerequisites).mockResolvedValue(state(null));
    vi.mocked(streamPrerequisites).mockImplementation(
      async (_topic, _file, _section, _input, signal) =>
        await new Promise<void>((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
        }),
    );
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result, unmount } = renderHook(() => usePrerequisites({ ...options, activityApi }));
    await waitFor(() => expect(result.current.loading).toBe(false));

    let generation: Promise<void> | undefined;
    act(() => {
      generation = result.current.generate();
    });
    await waitFor(() => expect(streamPrerequisites).toHaveBeenCalledOnce());
    unmount();
    await act(async () => generation);

    expect(readPrerequisites).toHaveBeenCalledOnce();
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('explicit Stop aborts generation and reloads durable saved state', async () => {
    vi.mocked(readPrerequisites).mockResolvedValue(state(null));
    vi.mocked(streamPrerequisites).mockImplementation(
      async (_topic, _file, _section, _input, signal) =>
        await new Promise<void>((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
        }),
    );
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result } = renderHook(() => usePrerequisites({ ...options, activityApi }));
    await waitFor(() => expect(result.current.loading).toBe(false));

    let generation: Promise<void> | undefined;
    act(() => {
      generation = result.current.generate();
    });
    await waitFor(() => expect(streamPrerequisites).toHaveBeenCalledOnce());
    await act(async () => result.current.stop());
    await act(async () => generation);

    expect(readPrerequisites).toHaveBeenCalledTimes(2);
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('aborts an in-flight generation when the map input changes to an incomplete selection', async () => {
    vi.mocked(readPrerequisites).mockResolvedValue(state(null));
    let generationSignal: AbortSignal | undefined;
    vi.mocked(streamPrerequisites).mockImplementation(async (_topic, _file, _section, _input, signal) => {
      generationSignal = signal;
      await new Promise<void>((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
      });
    });
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result, rerender } = renderHook((props) => usePrerequisites(props), {
      initialProps: { ...options, activityApi },
    });
    await waitFor(() => expect(result.current.loading).toBe(false));

    let generation: Promise<void> | undefined;
    act(() => {
      generation = result.current.generate();
    });
    await waitFor(() => expect(streamPrerequisites).toHaveBeenCalledOnce());
    rerender({ ...options, activityApi, fileId: 'file-b', sectionId: '', mapRevision: '' });
    await act(async () => generation);

    expect(generationSignal?.aborted).toBe(true);
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('a section change aborts the saved-state read and ignores its late response', async () => {
    const late = deferred<PrerequisiteState>();
    const sectionB = { ...state(null), attempts: [], assessments: [] };
    vi.mocked(readPrerequisites).mockImplementation(async (_topic, _file, section) =>
      section === 'section-a' ? late.promise : sectionB,
    );
    const { result, rerender } = renderHook((props) => usePrerequisites(props), { initialProps: options });

    rerender({ ...options, sectionId: 'section-b' });
    expect(vi.mocked(readPrerequisites).mock.calls[0]?.[3]?.aborted).toBe(true);
    await waitFor(() => expect(result.current.state).toEqual(sectionB));
    await act(async () => late.resolve(state(assessment)));

    expect(result.current.state).toEqual(sectionB);
    expect(result.current.assessment).toBeNull();
  });

  test('a failed read blocks generation with its message until a reload succeeds', async () => {
    vi.mocked(readPrerequisites)
      .mockRejectedValueOnce(new Error('Prerequisite history is unreadable.'))
      .mockResolvedValueOnce(state(assessment));
    const { result } = renderHook(() => usePrerequisites(options));
    await waitFor(() => expect(result.current.error).toBe('Prerequisite history is unreadable.'));
    expect(result.current).toMatchObject({ loading: false, blockedReason: 'Prerequisite history is unreadable.' });

    act(() => result.current.reload());

    await waitFor(() => expect(result.current.assessment).toEqual(assessment));
    expect(result.current).toMatchObject({ error: '', blockedReason: '' });
  });

  test('events from a generation whose section changed do not reach the new section', async () => {
    vi.mocked(readPrerequisites).mockResolvedValue(state(null));
    const release = deferred<void>();
    let emit!: Parameters<typeof streamPrerequisites>[5];
    vi.mocked(streamPrerequisites).mockImplementation(async (_topic, _file, _section, _input, _signal, onEvent) => {
      emit = onEvent;
      await release.promise;
    });
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const refreshProficiency = vi.fn(async () => undefined);
    const { result, rerender } = renderHook((props) => usePrerequisites(props), {
      initialProps: { ...options, activityApi, refreshProficiency },
    });
    await waitFor(() => expect(result.current.loading).toBe(false));
    let generation!: Promise<void>;
    act(() => {
      generation = result.current.generate();
    });
    await waitFor(() => expect(streamPrerequisites).toHaveBeenCalledOnce());

    rerender({ ...options, activityApi, refreshProficiency, sectionId: 'section-b' });
    expect(vi.mocked(streamPrerequisites).mock.calls[0]?.[4].aborted).toBe(true);
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(async () => {
      emit({ type: 'progress', attempt_id: completedAttempt.id, phase: 'generating' });
      emit({ type: 'error', attempt_id: completedAttempt.id, message: 'Old section failed.' });
      release.resolve();
      await generation;
    });

    expect(result.current).toMatchObject({ error: '', progress: '', running: false });
    expect(readPrerequisites).toHaveBeenCalledTimes(2);
    expect(refreshProficiency).not.toHaveBeenCalled();
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('an error event keeps the prior assessment, reloads saved state and skips the proficiency refresh', async () => {
    vi.mocked(readPrerequisites).mockResolvedValue(state(assessment));
    vi.mocked(streamPrerequisites).mockImplementation(async (_topic, _file, _section, _input, _signal, onEvent) => {
      onEvent({ type: 'error', attempt_id: 'attempt-2', message: 'The model returned no requirements.' });
    });
    const refreshProficiency = vi.fn(async () => undefined);
    const { result } = renderHook(() => usePrerequisites({ ...options, refreshProficiency }));
    await waitFor(() => expect(result.current.assessment).toEqual(assessment));

    await act(async () => result.current.generate());

    expect(result.current).toMatchObject({ assessment, error: 'The model returned no requirements.', progress: '' });
    expect(readPrerequisites).toHaveBeenCalledTimes(2);
    expect(refreshProficiency).not.toHaveBeenCalled();
  });

  test('reports when the assessment saved but My proficiency could not refresh', async () => {
    vi.mocked(readPrerequisites).mockResolvedValueOnce(state(null)).mockResolvedValueOnce(state(assessment));
    vi.mocked(streamPrerequisites).mockImplementation(async (_topic, _file, _section, _input, _signal, onEvent) => {
      onEvent({
        type: 'done',
        attempt_id: completedAttempt.id,
        assessment,
        proficiency_revision: 3,
        attempt: completedAttempt,
      });
    });
    const refreshProficiency = vi.fn(async () => {
      throw new Error('Proficiency service unavailable.');
    });
    const { result } = renderHook(() => usePrerequisites({ ...options, refreshProficiency }));
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => result.current.generate());

    expect(result.current.assessment).toEqual(assessment);
    expect(result.current.error).toBe(
      'The assessment was saved, but My proficiency could not refresh: Proficiency service unavailable.',
    );
  });

  test.each<[string, Partial<Options>, PrerequisiteState, string]>([
    ['no section', { sectionId: '' }, state(null), 'Select a section to assess its prerequisites.'],
    [
      'a map that is not ready',
      { mapReady: false },
      state(null),
      'Rebuild the document map before generating prerequisites.',
    ],
    [
      'saved state from another map revision',
      {},
      { ...state(null), map_revision: 'f'.repeat(64) },
      'The document map changed. Reload this section state.',
    ],
    [
      'no selected CV',
      { activeCvId: null, activeCvHash: null },
      state(null),
      'Select a ready CV in My proficiency first.',
    ],
    [
      'a different selected CV',
      { activeCvHash: 'e'.repeat(64) },
      state(null),
      'The selected CV changed. Reload this section state.',
    ],
    [
      'no installed model',
      { modelId: undefined },
      state(null),
      'Select an installed model in Settings before generating.',
    ],
  ])('blocks generation with %s', async (_name, overrides, saved, reason) => {
    vi.mocked(readPrerequisites).mockResolvedValue(saved);
    const { result } = renderHook(() => usePrerequisites({ ...options, ...overrides }));
    await waitFor(() => expect(result.current.blockedReason).toBe(reason));

    await act(async () => result.current.generate());

    expect(streamPrerequisites).not.toHaveBeenCalled();
  });

  test('a same-tick second generate starts one stream, and a busy workspace starts none', async () => {
    vi.mocked(readPrerequisites).mockResolvedValue(state(null));
    vi.mocked(streamPrerequisites).mockImplementation((_topic, _file, _section, _input, signal) =>
      pendingUntilAborted(signal),
    );
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result, rerender } = renderHook((props: Options) => usePrerequisites(props), {
      initialProps: { ...options, activityApi } as Options,
    });
    await waitFor(() => expect(result.current.loading).toBe(false));

    let first!: Promise<void>;
    act(() => {
      first = result.current.generate();
      void result.current.generate();
    });
    expect(streamPrerequisites).toHaveBeenCalledOnce();
    expect(activityApi.begin).toHaveBeenCalledOnce();
    await act(async () => {
      await result.current.stop();
      await first;
    });

    rerender({ ...options, activityApi, activity: 'uploading' });
    await act(async () => result.current.generate());
    expect(streamPrerequisites).toHaveBeenCalledOnce();
    expect(activityApi.begin).toHaveBeenCalledOnce();
  });

  test('returning to a section does not show an error event from its abandoned generation', async () => {
    const release = deferred<void>();
    let emit!: Parameters<typeof streamPrerequisites>[5];
    vi.mocked(streamPrerequisites).mockImplementation(async (_topic, _file, _section, _input, _signal, onEvent) => {
      emit = onEvent;
      await release.promise;
    });
    const sectionAReturn = deferred<PrerequisiteState>();
    vi.mocked(readPrerequisites)
      .mockResolvedValueOnce(state(null))
      .mockResolvedValueOnce(state(null))
      .mockImplementationOnce(() => sectionAReturn.promise);
    const { result, rerender } = renderHook((props: Options) => usePrerequisites(props), { initialProps: options });
    await waitFor(() => expect(result.current.loading).toBe(false));
    let generation!: Promise<void>;
    act(() => {
      generation = result.current.generate();
    });
    await waitFor(() => expect(streamPrerequisites).toHaveBeenCalledOnce());
    rerender({ ...options, sectionId: 'section-b' });
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(async () => {
      emit({ type: 'error', attempt_id: completedAttempt.id, message: 'Abandoned generation failed.' });
      release.resolve();
      await generation;
    });

    rerender(options);

    expect(result.current.error).toBe('');
    expect(result.current.blockedReason).toBe('Loading saved prerequisite state…');
    await act(async () => sectionAReturn.resolve(state(null)));
  });
});
