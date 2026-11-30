import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { draftTopicProgress, getTopicProgress, saveTopicProgress } from '../src/api/topicProgress';
import { useTopicProgress } from '../src/hooks/useTopicProgress';
import type { MessageVersioning } from '../src/state/messageReprocessing';
import { deferred, pendingUntilAborted } from './hookHarness';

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
const selection: MessageVersioning = {
  session_revision: 'a'.repeat(64),
  active_path_id: '11111111-1111-4111-8111-111111111111',
  paths: [
    {
      id: '11111111-1111-4111-8111-111111111111',
      message_ids: [
        '22222222-2222-4222-8222-222222222222',
        '33333333-3333-4333-8333-333333333333',
        '44444444-4444-4444-8444-444444444444',
      ],
    },
  ],
  versions: [],
};
const selectionChanges: Array<[string, NonNullable<MessageVersioning>]> = [
  [
    'path',
    {
      ...selection,
      active_path_id: '55555555-5555-4555-8555-555555555555',
      paths: [{ ...selection.paths[0], id: '55555555-5555-4555-8555-555555555555' }],
    },
  ],
  ['revision', { ...selection, session_revision: 'b'.repeat(64) }],
];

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

  test('draft sends the captured path selection and exact range IDs', async () => {
    vi.mocked(getTopicProgress).mockResolvedValue(record(5, 'Saved note'));
    vi.mocked(draftTopicProgress).mockResolvedValue({
      revision: 5,
      progress: 'Generated note',
      start_index: 0,
      end_index: 2,
      path_id: selection.active_path_id,
      session_revision: selection.session_revision,
      message_ids: selection.paths[0].message_ids.slice(0, 2),
    });
    const { result } = renderHook(() =>
      useTopicProgress({
        topicId: 'topic-a',
        conversationId: 'conversation-a',
        activity: 'idle',
        activityApi,
        selection,
      }),
    );
    await waitFor(() => expect(result.current.baseRevision).toBe(5));

    await act(async () =>
      result.current.draft({
        startIndex: 0,
        endIndex: 2,
        model: 'local-model',
        contextLimit: 4096,
        think: false,
        pathId: selection.active_path_id,
        sessionRevision: selection.session_revision,
        messageIds: selection.paths[0].message_ids.slice(0, 2),
      }),
    );

    expect(draftTopicProgress).toHaveBeenCalledWith(
      'topic-a',
      expect.objectContaining({
        path_id: selection.active_path_id,
        session_revision: selection.session_revision,
        message_ids: selection.paths[0].message_ids.slice(0, 2),
      }),
      expect.any(AbortSignal),
    );
  });

  test('rejects a stale path tuple before starting the shared activity', async () => {
    vi.mocked(getTopicProgress).mockResolvedValue(record(5, 'Saved note'));
    const { result } = renderHook(() =>
      useTopicProgress({
        topicId: 'topic-a',
        conversationId: 'conversation-a',
        activity: 'idle',
        activityApi,
        selection,
      }),
    );
    await waitFor(() => expect(result.current.baseRevision).toBe(5));

    await act(async () =>
      result.current.draft({
        startIndex: 0,
        endIndex: 2,
        model: 'local-model',
        contextLimit: 4096,
        think: false,
        pathId: selection.active_path_id,
        sessionRevision: 'f'.repeat(64),
        messageIds: selection.paths[0].message_ids.slice(0, 2),
      }),
    );

    expect(activityApi.begin).not.toHaveBeenCalled();
    expect(activityApi.end).not.toHaveBeenCalled();
    expect(draftTopicProgress).not.toHaveBeenCalled();
    expect(result.current.error).toMatch(/conversation path changed/i);
  });

  test.each(selectionChanges)(
    'selection %s changes abort an in-flight draft and preserve the editor',
    async (_change, nextSelection) => {
      let finishDraft: ((value: Awaited<ReturnType<typeof draftTopicProgress>>) => void) | undefined;
      vi.mocked(getTopicProgress).mockResolvedValue(record(5, 'Saved note'));
      vi.mocked(draftTopicProgress).mockImplementation(() => new Promise((resolve) => (finishDraft = resolve)));
      const { result, rerender } = renderHook(
        ({ versioning }: { versioning: MessageVersioning }) =>
          useTopicProgress({
            topicId: 'topic-a',
            conversationId: 'conversation-a',
            activity: 'idle',
            activityApi,
            selection: versioning,
          }),
        { initialProps: { versioning: selection } },
      );
      await waitFor(() => expect(result.current.baseRevision).toBe(5));
      act(() => result.current.edit('Keep my draft note'));
      let task: Promise<void> | undefined;
      act(() => {
        task = result.current.draft({
          startIndex: 0,
          endIndex: 2,
          model: 'local-model',
          contextLimit: 4096,
          think: false,
          pathId: selection.active_path_id,
          sessionRevision: selection.session_revision,
          messageIds: selection.paths[0].message_ids.slice(0, 2),
        });
      });

      rerender({ versioning: nextSelection });
      await waitFor(() => expect(vi.mocked(draftTopicProgress).mock.calls[0]?.[2]?.aborted).toBe(true));
      await act(async () => {
        finishDraft?.({
          revision: 5,
          progress: 'Stale path answer',
          start_index: 0,
          end_index: 2,
          path_id: selection.active_path_id,
          session_revision: selection.session_revision,
          message_ids: selection.paths[0].message_ids.slice(0, 2),
        });
        await task;
      });

      expect(result.current.candidate).toBe('Keep my draft note');
    },
  );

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

  test('unmount aborts the initial load', () => {
    vi.mocked(getTopicProgress).mockImplementation((_topic, signal) => pendingUntilAborted(signal));
    const { unmount } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );

    unmount();

    expect(vi.mocked(getTopicProgress).mock.calls[0]?.[1]?.aborted).toBe(true);
  });

  test('unmount aborts an in-flight save and releases the activity once', async () => {
    vi.mocked(getTopicProgress).mockResolvedValue(record(3, 'Saved note'));
    vi.mocked(saveTopicProgress).mockImplementation((_topic, _input, signal) => pendingUntilAborted(signal));
    const { result, unmount } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.candidate).toBe('Saved note'));
    act(() => result.current.edit('Edited'));
    let saving!: Promise<void>;
    act(() => {
      saving = result.current.save();
    });

    unmount();
    await saving;

    expect(vi.mocked(saveTopicProgress).mock.calls[0]?.[2]?.aborted).toBe(true);
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('a topic change aborts an in-flight save and ignores its late result', async () => {
    const lateSave = deferred<ReturnType<typeof record>>();
    vi.mocked(getTopicProgress).mockImplementation(async (topic) =>
      topic === 'topic-a' ? record(3, 'Topic A note') : record(8, 'Topic B note'),
    );
    vi.mocked(saveTopicProgress).mockImplementation(() => lateSave.promise);
    const { result, rerender } = renderHook(
      ({ topicId }: { topicId: string }) =>
        useTopicProgress({ topicId, conversationId: 'conversation-a', activity: 'idle', activityApi }),
      { initialProps: { topicId: 'topic-a' } },
    );
    await waitFor(() => expect(result.current.candidate).toBe('Topic A note'));
    act(() => result.current.edit('Topic A edit'));
    let saving!: Promise<void>;
    act(() => {
      saving = result.current.save();
    });

    rerender({ topicId: 'topic-b' });
    expect(vi.mocked(saveTopicProgress).mock.calls[0]?.[2]?.aborted).toBe(true);
    await waitFor(() => expect(result.current.candidate).toBe('Topic B note'));
    await act(async () => {
      lateSave.resolve(record(4, 'Topic A edit'));
      await saving;
    });

    expect(result.current).toMatchObject({ candidate: 'Topic B note', baseRevision: 8, dirty: false, error: '' });
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('a topic change aborts an in-flight refresh', async () => {
    vi.mocked(getTopicProgress)
      .mockResolvedValueOnce(record(3, 'Topic A note'))
      .mockImplementationOnce((_topic, signal) => pendingUntilAborted(signal))
      .mockResolvedValueOnce(record(8, 'Topic B note'));
    const { result, rerender } = renderHook(
      ({ topicId }: { topicId: string }) =>
        useTopicProgress({ topicId, conversationId: 'conversation-a', activity: 'idle', activityApi }),
      { initialProps: { topicId: 'topic-a' } },
    );
    await waitFor(() => expect(result.current.candidate).toBe('Topic A note'));
    let refreshing!: Promise<void>;
    act(() => {
      refreshing = result.current.refresh();
    });

    rerender({ topicId: 'topic-b' });

    expect(vi.mocked(getTopicProgress).mock.calls[1]?.[1]?.aborted).toBe(true);
    await waitFor(() => expect(result.current.candidate).toBe('Topic B note'));
    await act(async () => refreshing);
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('a failed load is shown, and refresh recovers and clears it', async () => {
    vi.mocked(getTopicProgress)
      .mockRejectedValueOnce(new Error('Progress file is unreadable.'))
      .mockResolvedValueOnce(record(2, 'Recovered note'));
    const { result } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.error).toBe('Progress file is unreadable.'));
    expect(result.current.loading).toBe(false);

    await act(async () => result.current.refresh());

    expect(result.current).toMatchObject({ candidate: 'Recovered note', baseRevision: 2, error: '' });
    expect(activityApi.begin).toHaveBeenCalledWith('refreshProgress');
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('refresh waits for the initial load instead of starting a second read', async () => {
    const initial = deferred<ReturnType<typeof record>>();
    vi.mocked(getTopicProgress).mockImplementation(() => initial.promise);
    const { result } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );

    await act(async () => result.current.refresh());

    expect(getTopicProgress).toHaveBeenCalledOnce();
    expect(activityApi.begin).not.toHaveBeenCalled();
    await act(async () => initial.resolve(record(1, 'Saved')));
  });

  test('a same-tick second save sends one request, and an unchanged editor sends none', async () => {
    const save = deferred<ReturnType<typeof record>>();
    vi.mocked(getTopicProgress).mockResolvedValue(record(3, 'Saved note'));
    vi.mocked(saveTopicProgress).mockImplementation(() => save.promise);
    const { result } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.candidate).toBe('Saved note'));

    await act(async () => result.current.save());
    expect(saveTopicProgress).not.toHaveBeenCalled();

    act(() => result.current.edit('Edited'));
    let first!: Promise<void>;
    act(() => {
      first = result.current.save();
      void result.current.save();
    });
    await act(async () => {
      save.resolve(record(4, 'Edited'));
      await first;
    });

    expect(saveTopicProgress).toHaveBeenCalledOnce();
    expect(activityApi.begin).toHaveBeenCalledOnce();
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('cancelDraft aborts quietly and keeps the candidate', async () => {
    vi.mocked(getTopicProgress).mockResolvedValue(record(4, 'Saved note'));
    vi.mocked(draftTopicProgress).mockImplementation((_topic, _input, signal) => pendingUntilAborted(signal));
    const { result } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.candidate).toBe('Saved note'));
    let drafting!: Promise<void>;
    act(() => {
      drafting = result.current.draft({
        startIndex: 0,
        endIndex: 2,
        model: 'local-model',
        contextLimit: 4096,
        think: false,
      });
    });

    await act(async () => {
      result.current.cancelDraft();
      await drafting;
    });

    expect(vi.mocked(draftTopicProgress).mock.calls[0]?.[2]?.aborted).toBe(true);
    expect(result.current).toMatchObject({ candidate: 'Saved note', error: '' });
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('a failed draft shows its message and keeps the candidate', async () => {
    vi.mocked(getTopicProgress).mockResolvedValue(record(4, 'Saved note'));
    vi.mocked(draftTopicProgress).mockRejectedValue(new Error('The local model is not installed.'));
    const { result } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.candidate).toBe('Saved note'));

    await act(async () =>
      result.current.draft({ startIndex: 0, endIndex: 2, model: 'local-model', contextLimit: 4096, think: false }),
    );

    expect(result.current).toMatchObject({ candidate: 'Saved note', error: 'The local model is not installed.' });
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('saving aborts an in-flight draft', async () => {
    vi.mocked(getTopicProgress).mockResolvedValue(record(4, 'Saved note'));
    vi.mocked(draftTopicProgress).mockImplementation((_topic, _input, signal) => pendingUntilAborted(signal));
    vi.mocked(saveTopicProgress).mockResolvedValue(record(5, 'Manual note'));
    const { result } = renderHook(() =>
      useTopicProgress({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.candidate).toBe('Saved note'));
    act(() => result.current.edit('Manual note'));
    let drafting!: Promise<void>;
    act(() => {
      drafting = result.current.draft({
        startIndex: 0,
        endIndex: 2,
        model: 'local-model',
        contextLimit: 4096,
        think: false,
      });
    });

    await act(async () => {
      await result.current.save();
      await drafting;
    });

    expect(vi.mocked(draftTopicProgress).mock.calls[0]?.[2]?.aborted).toBe(true);
    expect(result.current).toMatchObject({ candidate: 'Manual note', baseRevision: 5, dirty: false, error: '' });
  });
});
