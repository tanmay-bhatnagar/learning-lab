import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { draftTopicProgress, getTopicProgress, saveTopicProgress } from '../src/api/topicProgress';
import { useTopicProgress } from '../src/hooks/useTopicProgress';

vi.mock('../src/api/topicProgress', () => ({
  draftTopicProgress: vi.fn(),
  getTopicProgress: vi.fn(),
  saveTopicProgress: vi.fn(),
}));

const record = (revision: number, progress: string) => ({
  version: 1 as const,
  revision,
  updated_at: revision ? '2026-10-20T12:30:00Z' : null,
  progress,
});

const activityApi = { begin: vi.fn(() => true), end: vi.fn() };

describe('useTopicProgress', () => {
  afterEach(() => {
    vi.resetAllMocks();
    activityApi.begin.mockReturnValue(true);
  });

  test('loads server state and saves against its revision', async () => {
    vi.mocked(getTopicProgress).mockResolvedValue(record(3, 'Saved note'));
    vi.mocked(saveTopicProgress).mockResolvedValue(record(4, 'Edited note'));
    const { result } = renderHook(() =>
      useTopicProgress({
        topicId: 'topic-a',
        conversationId: 'conversation-a',
        activity: 'idle',
        activityApi,
      }),
    );

    await waitFor(() => expect(result.current.candidate).toBe('Saved note'));
    act(() => result.current.edit('Edited note'));
    await act(async () => result.current.save());

    expect(saveTopicProgress).toHaveBeenCalledWith(
      'topic-a',
      { expected_revision: 3, progress: 'Edited note' },
      expect.any(AbortSignal),
    );
    expect(result.current).toMatchObject({ candidate: 'Edited note', baseRevision: 4, dirty: false });
  });

  test('refresh preserves a dirty candidate unless discard is explicit', async () => {
    vi.mocked(getTopicProgress)
      .mockResolvedValueOnce(record(2, 'Saved'))
      .mockResolvedValueOnce(record(3, 'Remote'))
      .mockResolvedValueOnce(record(4, 'Latest remote'));
    const { result } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.candidate).toBe('Saved'));
    act(() => result.current.edit('Unsaved correction'));

    await act(async () => result.current.refresh());
    expect(result.current.candidate).toBe('Unsaved correction');
    expect(result.current.error).toMatch(/unsaved/i);
    expect(result.current.baseRevision).toBe(2);

    await act(async () => result.current.refresh({ discardCandidate: true }));
    expect(result.current).toMatchObject({ candidate: 'Latest remote', baseRevision: 4, dirty: false });
  });

  test('draft captures the saved revision and range and preserves edits made while it runs', async () => {
    let finishDraft: ((value: Awaited<ReturnType<typeof draftTopicProgress>>) => void) | undefined;
    vi.mocked(getTopicProgress).mockResolvedValue(record(5, 'Saved note'));
    vi.mocked(draftTopicProgress).mockImplementation(() => new Promise((resolve) => (finishDraft = resolve)));
    const { result } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.baseRevision).toBe(5));

    let task: Promise<void> | undefined;
    act(() => {
      task = result.current.draft({
        startIndex: 2,
        endIndex: 4,
        model: 'local-model',
        contextLimit: 4096,
        think: false,
      });
    });
    expect(draftTopicProgress).toHaveBeenCalledWith(
      'topic-a',
      {
        conversation_id: 'conversation-a',
        expected_revision: 5,
        start_index: 2,
        end_index: 4,
        model: 'local-model',
        context_limit: 4096,
        think: false,
      },
      expect.any(AbortSignal),
    );
    act(() => result.current.edit('Manual edit while drafting'));
    await act(async () => {
      finishDraft?.({ revision: 5, progress: 'Generated note', start_index: 2, end_index: 4 });
      await task;
    });

    expect(result.current.candidate).toBe('Manual edit while drafting');
    expect(result.current.error).toMatch(/changed while the draft/i);
  });

  test('a failed save retains the candidate and captured revision', async () => {
    vi.mocked(getTopicProgress).mockResolvedValue(record(7, 'Saved note'));
    vi.mocked(saveTopicProgress).mockRejectedValue(new Error('Topic progress changed; refresh before saving.'));
    const { result } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.baseRevision).toBe(7));
    act(() => result.current.edit('Keep this candidate'));

    await act(async () => result.current.save());

    expect(result.current).toMatchObject({ candidate: 'Keep this candidate', baseRevision: 7, dirty: true });
    expect(result.current.error).toMatch(/changed/i);
  });

  test('topic changes abort the old read and ignore late responses', async () => {
    let finishFirst: ((value: ReturnType<typeof record>) => void) | undefined;
    vi.mocked(getTopicProgress)
      .mockImplementationOnce(() => new Promise((resolve) => (finishFirst = resolve)))
      .mockResolvedValueOnce(record(9, 'Topic B note'));
    const { result, rerender } = renderHook(
      ({ topicId }: { topicId: string }) =>
        useTopicProgress({ topicId, conversationId: 'conversation-a', activity: 'idle', activityApi }),
      { initialProps: { topicId: 'topic-a' } },
    );
    await waitFor(() => expect(getTopicProgress).toHaveBeenCalledTimes(1));

    rerender({ topicId: 'topic-b' });
    await waitFor(() => expect(result.current.candidate).toBe('Topic B note'));
    await act(async () => finishFirst?.(record(2, 'Stale topic note')));

    expect(result.current.candidate).toBe('Topic B note');
    expect(vi.mocked(getTopicProgress).mock.calls[0]?.[1]?.aborted).toBe(true);
  });

  test('conversation changes abort a draft without clearing the existing candidate', async () => {
    let finishDraft: ((value: Awaited<ReturnType<typeof draftTopicProgress>>) => void) | undefined;
    vi.mocked(getTopicProgress).mockResolvedValue(record(4, 'Saved note'));
    vi.mocked(draftTopicProgress).mockImplementation(() => new Promise((resolve) => (finishDraft = resolve)));
    const { result, rerender } = renderHook(
      ({ conversationId }: { conversationId: string }) =>
        useTopicProgress({ topicId: 'topic-a', conversationId, activity: 'idle', activityApi }),
      { initialProps: { conversationId: 'conversation-a' } },
    );
    await waitFor(() => expect(result.current.candidate).toBe('Saved note'));
    act(() => result.current.edit('Existing candidate'));
    act(() => {
      void result.current.draft({
        startIndex: 0,
        endIndex: 2,
        model: 'local-model',
        contextLimit: 4096,
        think: false,
      });
    });

    rerender({ conversationId: 'conversation-b' });
    await waitFor(() => expect(vi.mocked(draftTopicProgress).mock.calls[0]?.[2]?.aborted).toBe(true));
    await act(async () => finishDraft?.({ revision: 4, progress: 'Stale draft', start_index: 0, end_index: 2 }));

    expect(result.current.candidate).toBe('Existing candidate');
  });
});
