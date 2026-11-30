import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { readSavedPrerequisites, type PrerequisiteAssessment, type PrerequisiteState } from '../src/api/prerequisites';
import { useFocusedAssessment } from '../src/hooks/useFocusedAssessment';
import { deferred, pendingUntilAborted } from './hookHarness';

vi.mock('../src/api/prerequisites', () => ({ readSavedPrerequisites: vi.fn() }));

const revision = 'a'.repeat(64);
const focus = {
  file_id: 'file-a',
  assessment_id: 'assessment-a',
  map_revision: revision,
  section_id: 'section-a',
};
const assessment: PrerequisiteAssessment = {
  attempt_id: 'attempt-a',
  assessment_id: focus.assessment_id,
  topic_id: 'topic-a',
  file_id: focus.file_id,
  map_revision: focus.map_revision,
  section_id: focus.section_id,
  cv_id: 'c'.repeat(32),
  cv_text_sha256: 'b'.repeat(64),
  source_sha256: 'd'.repeat(64),
  overview: 'Review the main concepts.',
  requirements: [
    {
      requirement_id: `req-${'e'.repeat(24)}`,
      concept: 'Basic Python',
      reason: 'Used in the examples.',
      question: 'Are you already comfortable with Basic Python?',
      source_labels: ['S1'],
      cv_background: 'not_stated',
      cv_source_labels: [],
      cv_quote: '',
      comfort: null,
      comfort_status: 'pending',
    },
  ],
  sources: [{ label: 'S1', unit_id: 'unit-a', source_refs: ['doc:section-a'], pages: [1] }],
  finished_at: '2026-10-13T10:01:00Z',
};
const savedState: PrerequisiteState = {
  schema_version: 1,
  topic_id: 'topic-a',
  file_id: 'file-a',
  map_revision: revision,
  selected_cv: null,
  attempts: [],
  assessments: [assessment],
  current_assessment: null,
};

describe('useFocusedAssessment', () => {
  test('reloads the exact historical completed assessment from the active conversation focus without a map fallback', async () => {
    vi.mocked(readSavedPrerequisites).mockResolvedValue(savedState);
    const { result } = renderHook(() => useFocusedAssessment('topic-a', focus, null));

    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(readSavedPrerequisites).toHaveBeenCalledWith('topic-a', 'file-a', 'assessment-a', expect.any(AbortSignal));
    expect(result.current.assessment).toEqual(assessment);
  });

  test('rejects history that does not match the full saved assessment identity', async () => {
    vi.mocked(readSavedPrerequisites).mockResolvedValue({ ...savedState, assessments: [] });
    const { result } = renderHook(() => useFocusedAssessment('topic-a', focus, null));

    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(result.current.assessment).toBeNull();
    expect(result.current.error).toMatch(/no longer available/i);
  });

  test('uses only the explicit map fallback when the conversation has no active focus', () => {
    vi.mocked(readSavedPrerequisites).mockClear();
    const { result } = renderHook(() => useFocusedAssessment('topic-a', null, assessment));

    expect(result.current.assessment).toEqual(assessment);
    expect(readSavedPrerequisites).not.toHaveBeenCalled();
  });

  test('reloads after the user asks to retry a missing saved assessment', async () => {
    vi.mocked(readSavedPrerequisites).mockResolvedValue({ ...savedState, assessments: [] });
    const { result } = renderHook(() => useFocusedAssessment('topic-a', focus, null));
    await waitFor(() => expect(result.current.error).not.toBe(''));
    vi.mocked(readSavedPrerequisites).mockResolvedValue(savedState);

    await act(async () => result.current.reload());

    await waitFor(() => expect(result.current.assessment).toEqual(assessment));
  });

  test('a focus change aborts the old read and ignores its late result', async () => {
    const otherFocus = { ...focus, assessment_id: 'assessment-b' };
    const otherAssessment = { ...assessment, assessment_id: 'assessment-b' };
    const late = deferred<PrerequisiteState>();
    vi.mocked(readSavedPrerequisites).mockReset();
    vi.mocked(readSavedPrerequisites)
      .mockImplementationOnce(() => late.promise)
      .mockResolvedValueOnce({ ...savedState, assessments: [otherAssessment] });
    const { result, rerender } = renderHook(({ active }) => useFocusedAssessment('topic-a', active, null), {
      initialProps: { active: focus },
    });

    rerender({ active: otherFocus });
    expect(vi.mocked(readSavedPrerequisites).mock.calls[0]?.[3]?.aborted).toBe(true);
    await waitFor(() => expect(result.current.assessment).toEqual(otherAssessment));
    await act(async () => late.resolve(savedState));

    expect(result.current.assessment).toEqual(otherAssessment);
    expect(result.current.error).toBe('');
  });

  test('a late failure for the previous focus is not shown for the current one', async () => {
    const late = deferred<PrerequisiteState>();
    const current = deferred<PrerequisiteState>();
    vi.mocked(readSavedPrerequisites).mockReset();
    vi.mocked(readSavedPrerequisites)
      .mockImplementationOnce(() => late.promise)
      .mockImplementationOnce(() => current.promise);
    const { result, rerender } = renderHook(({ active }) => useFocusedAssessment('topic-a', active, null), {
      initialProps: { active: focus },
    });
    rerender({ active: { ...focus, assessment_id: 'assessment-b' } });

    await act(async () => late.reject(new Error('Old history unreadable.')));

    expect(result.current).toMatchObject({ error: '', loading: true, assessment: null });
    await act(async () => current.reject(new Error('Current history unreadable.')));
    expect(result.current).toMatchObject({ error: 'Current history unreadable.', loading: false });
  });

  test('rejects a saved assessment that belongs to another topic', async () => {
    vi.mocked(readSavedPrerequisites).mockResolvedValue({
      ...savedState,
      assessments: [{ ...assessment, topic_id: 'topic-b' }],
    });
    const { result } = renderHook(() => useFocusedAssessment('topic-a', focus, null));

    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(result.current.assessment).toBeNull();
    expect(result.current.error).toMatch(/no longer available/i);
  });

  test('clearing the focus aborts the read and shows the map fallback immediately', async () => {
    vi.mocked(readSavedPrerequisites).mockReset();
    vi.mocked(readSavedPrerequisites).mockImplementation((_topic, _file, _assessment, signal) =>
      pendingUntilAborted(signal),
    );
    const fallback = { ...assessment, assessment_id: 'map-assessment' };
    const { result, rerender } = renderHook(
      ({ active }: { active: typeof focus | null }) => useFocusedAssessment('topic-a', active, fallback),
      { initialProps: { active: focus as typeof focus | null } },
    );
    expect(result.current).toMatchObject({ assessment: null, loading: true });

    rerender({ active: null });

    expect(vi.mocked(readSavedPrerequisites).mock.calls[0]?.[3]?.aborted).toBe(true);
    expect(result.current).toEqual({ assessment: fallback, loading: false, error: '', reload: expect.any(Function) });
  });

  test('unmount aborts the saved assessment read', () => {
    vi.mocked(readSavedPrerequisites).mockReset();
    vi.mocked(readSavedPrerequisites).mockImplementation((_topic, _file, _assessment, signal) =>
      pendingUntilAborted(signal),
    );
    const { unmount } = renderHook(() => useFocusedAssessment('topic-a', focus, null));

    unmount();

    expect(vi.mocked(readSavedPrerequisites).mock.calls[0]?.[3]?.aborted).toBe(true);
  });

  test('returning to a focus does not show the failure of its abandoned read', async () => {
    const abandoned = deferred<PrerequisiteState>();
    const otherFocus = { ...focus, assessment_id: 'assessment-b' };
    vi.mocked(readSavedPrerequisites).mockReset();
    vi.mocked(readSavedPrerequisites)
      .mockImplementationOnce(() => abandoned.promise)
      .mockResolvedValueOnce({ ...savedState, assessments: [{ ...assessment, assessment_id: 'assessment-b' }] })
      .mockImplementationOnce((_topic, _file, _assessment, signal) => pendingUntilAborted(signal));
    const { result, rerender } = renderHook(({ active }) => useFocusedAssessment('topic-a', active, null), {
      initialProps: { active: focus },
    });
    rerender({ active: otherFocus });
    await waitFor(() => expect(result.current.assessment?.assessment_id).toBe('assessment-b'));
    await act(async () => abandoned.reject(new Error('Old history unreadable.')));

    rerender({ active: focus });

    expect(result.current).toMatchObject({ error: '', loading: true, assessment: null });
  });
});
