import { renderHook, waitFor, act } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { getLearnerContext, updateLearnerContext } from '../src/api/learnerContext';
import { useLearnerContext } from '../src/hooks/useLearnerContext';
import { activityLedger, deferred, pendingUntilAborted, useLedgerActivity } from './hookHarness';

vi.mock('../src/api/learnerContext', () => ({
  getLearnerContext: vi.fn(),
  updateLearnerContext: vi.fn(),
}));

const apiState = (revision: number, include_cv: boolean) => ({
  schema_version: 1 as const,
  revision,
  include_cv,
  active_assessment: null,
});

describe('useLearnerContext', () => {
  afterEach(() => vi.resetAllMocks());

  test('loads the selected conversation preference and saves only the requested flag at its current revision', async () => {
    vi.mocked(getLearnerContext).mockResolvedValue(apiState(4, false));
    vi.mocked(updateLearnerContext).mockResolvedValue(apiState(5, true));
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result } = renderHook(() =>
      useLearnerContext({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );

    await waitFor(() => expect(result.current.preference?.revision).toBe(4));
    await act(async () => result.current.setIncludeCv(true));

    expect(getLearnerContext).toHaveBeenCalledWith('topic-a', 'conversation-a', expect.any(AbortSignal));
    expect(activityApi.begin).toHaveBeenCalledWith('saveLearnerContext');
    expect(updateLearnerContext).toHaveBeenCalledWith(
      'topic-a',
      'conversation-a',
      {
        expected_revision: 4,
        include_cv: true,
      },
      expect.any(AbortSignal),
    );
    expect(result.current.preference).toEqual(apiState(5, true));
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('retains the server value and exposes conflicts instead of optimistically changing it', async () => {
    vi.mocked(getLearnerContext).mockResolvedValue(apiState(2, true));
    vi.mocked(updateLearnerContext).mockRejectedValue(new Error('revision conflict'));
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result } = renderHook(() =>
      useLearnerContext({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.preference?.include_cv).toBe(true));

    await act(async () => result.current.setIncludeCv(false));

    expect(result.current.preference).toEqual(apiState(2, true));
    expect(result.current.error).toMatch(/revision conflict/i);
  });

  test('aborts stale loads and adopts only the newly selected conversation', async () => {
    let finishFirst: ((value: ReturnType<typeof apiState>) => void) | undefined;
    vi.mocked(getLearnerContext)
      .mockImplementationOnce(() => new Promise((resolve) => (finishFirst = resolve)))
      .mockResolvedValueOnce(apiState(7, true));
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result, rerender } = renderHook(
      ({ conversationId }: { conversationId: string }) =>
        useLearnerContext({ topicId: 'topic-a', conversationId, activity: 'idle', activityApi }),
      { initialProps: { conversationId: 'conversation-a' } },
    );
    await waitFor(() => expect(getLearnerContext).toHaveBeenCalledTimes(1));

    rerender({ conversationId: 'conversation-b' });
    await waitFor(() => expect(result.current.preference?.revision).toBe(7));
    await act(async () => finishFirst?.(apiState(3, false)));

    expect(result.current.preference).toEqual(apiState(7, true));
    expect(vi.mocked(getLearnerContext).mock.calls[0]?.[2]?.aborted).toBe(true);
  });

  test('clears an earlier target error when a fresh load later succeeds', async () => {
    vi.mocked(getLearnerContext)
      .mockRejectedValueOnce(new Error('temporary failed load'))
      .mockResolvedValueOnce(apiState(2, false))
      .mockResolvedValueOnce(apiState(3, true));
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result, rerender } = renderHook(
      ({ conversationId }: { conversationId: string }) =>
        useLearnerContext({ topicId: 'topic-a', conversationId, activity: 'idle', activityApi }),
      { initialProps: { conversationId: 'conversation-a' } },
    );

    await waitFor(() => expect(result.current.error).toBe('temporary failed load'));

    rerender({ conversationId: 'conversation-b' });
    await waitFor(() => expect(result.current.preference?.revision).toBe(2));
    expect(result.current.error).toBe('');

    rerender({ conversationId: 'conversation-a' });
    await waitFor(() => expect(result.current.preference?.revision).toBe(3));
    expect(result.current.error).toBe('');
  });

  test('requests nothing without a topic and conversation', () => {
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result } = renderHook(() =>
      useLearnerContext({ topicId: null, conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );

    expect(getLearnerContext).not.toHaveBeenCalled();
    expect(result.current).toMatchObject({ preference: null, loading: false, error: '' });
  });

  test('unmount aborts the preference load', async () => {
    vi.mocked(getLearnerContext).mockImplementation((_topic, _conversation, signal) => pendingUntilAborted(signal));
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { unmount } = renderHook(() =>
      useLearnerContext({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );

    unmount();

    expect(vi.mocked(getLearnerContext).mock.calls[0]?.[2]?.aborted).toBe(true);
  });

  test('a conversation switch aborts an in-flight save, ignores its late result and allows a new save', async () => {
    const lateSave = deferred<ReturnType<typeof apiState>>();
    vi.mocked(getLearnerContext).mockImplementation(async (_topic, conversation) =>
      conversation === 'conversation-a' ? apiState(1, false) : apiState(4, false),
    );
    vi.mocked(updateLearnerContext)
      .mockImplementationOnce(() => lateSave.promise)
      .mockResolvedValueOnce(apiState(5, true));
    const ledger = activityLedger();
    const { result, rerender } = renderHook(
      ({ conversationId }: { conversationId: string }) => {
        const activity = useLedgerActivity(ledger);
        return useLearnerContext({
          topicId: 'topic-a',
          conversationId,
          activity: activity.activity,
          activityApi: activity,
        });
      },
      { initialProps: { conversationId: 'conversation-a' } },
    );
    await waitFor(() => expect(result.current.preference?.revision).toBe(1));
    let saving!: Promise<void>;
    act(() => {
      saving = result.current.setIncludeCv(true);
    });

    rerender({ conversationId: 'conversation-b' });
    expect(vi.mocked(updateLearnerContext).mock.calls[0]?.[3]?.aborted).toBe(true);
    await waitFor(() => expect(result.current.preference?.revision).toBe(4));
    await act(async () => {
      lateSave.resolve(apiState(2, true));
      await saving;
    });
    expect(result.current.preference).toEqual(apiState(4, false));
    expect(ledger.ends).toBe(1);

    await act(async () => result.current.setIncludeCv(true));
    expect(vi.mocked(updateLearnerContext).mock.calls[1]?.slice(0, 3)).toEqual([
      'topic-a',
      'conversation-b',
      { expected_revision: 4, include_cv: true },
    ]);
    expect(result.current.preference).toEqual(apiState(5, true));
    expect(ledger).toEqual({ begun: ['saveLearnerContext', 'saveLearnerContext'], ends: 2 });
  });

  test('a same-tick second toggle sends one request', async () => {
    const save = deferred<ReturnType<typeof apiState>>();
    vi.mocked(getLearnerContext).mockResolvedValue(apiState(1, false));
    vi.mocked(updateLearnerContext).mockImplementation(() => save.promise);
    const ledger = activityLedger();
    const { result } = renderHook(() => {
      const activity = useLedgerActivity(ledger);
      return useLearnerContext({
        topicId: 'topic-a',
        conversationId: 'conversation-a',
        activity: activity.activity,
        activityApi: activity,
      });
    });
    await waitFor(() => expect(result.current.preference).not.toBeNull());

    let first!: Promise<void>;
    let second!: Promise<void>;
    act(() => {
      first = result.current.setIncludeCv(true);
      second = result.current.setIncludeCv(true);
    });
    await act(async () => {
      save.resolve(apiState(2, true));
      await Promise.all([first, second]);
    });

    expect(updateLearnerContext).toHaveBeenCalledTimes(1);
    expect(ledger).toEqual({ begun: ['saveLearnerContext'], ends: 1 });
  });

  test('a failed save releases the activity, and a retry clears the error', async () => {
    vi.mocked(getLearnerContext).mockResolvedValue(apiState(1, false));
    vi.mocked(updateLearnerContext)
      .mockRejectedValueOnce(new Error('CV is revoked.'))
      .mockResolvedValueOnce(apiState(2, true));
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result } = renderHook(() =>
      useLearnerContext({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.preference).not.toBeNull());

    await act(async () => result.current.setIncludeCv(true));
    expect(result.current.error).toBe('CV is revoked.');
    expect(activityApi.end).toHaveBeenCalledOnce();

    await act(async () => result.current.setIncludeCv(true));
    expect(result.current.error).toBe('');
    expect(result.current.preference).toEqual(apiState(2, true));
    expect(activityApi.end).toHaveBeenCalledTimes(2);
  });

  test('an explicit reload recovers from a failed load', async () => {
    vi.mocked(getLearnerContext)
      .mockRejectedValueOnce(new Error('Preference file is corrupt.'))
      .mockResolvedValueOnce(apiState(6, true));
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result } = renderHook(() =>
      useLearnerContext({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.error).toBe('Preference file is corrupt.'));

    act(() => result.current.reload());
    expect(result.current.error).toBe('');
    await waitFor(() => expect(result.current.preference).toEqual(apiState(6, true)));
    expect(result.current.loading).toBe(false);
  });

  test.fails('BUG: reports loading after a failed load, so the panel shows loading beside the error', async () => {
    vi.mocked(getLearnerContext).mockRejectedValue(new Error('Preference file is corrupt.'));
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result } = renderHook(() =>
      useLearnerContext({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.error).toBe('Preference file is corrupt.'));

    expect(result.current.loading).toBe(false);
  });

  test('unmount aborts an in-flight save and releases the activity', async () => {
    vi.mocked(getLearnerContext).mockResolvedValue(apiState(1, false));
    vi.mocked(updateLearnerContext).mockImplementation((_topic, _conversation, _input, signal) =>
      pendingUntilAborted(signal),
    );
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result, unmount } = renderHook(() =>
      useLearnerContext({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.preference).not.toBeNull());
    let saving!: Promise<void>;
    act(() => {
      saving = result.current.setIncludeCv(true);
    });

    unmount();
    await saving;

    expect(vi.mocked(updateLearnerContext).mock.calls[0]?.[3]?.aborted).toBe(true);
    expect(activityApi.end).toHaveBeenCalledOnce();
  });

  test('its own in-flight guard sends one request even when the activity API admits both toggles', async () => {
    const save = deferred<ReturnType<typeof apiState>>();
    vi.mocked(getLearnerContext).mockResolvedValue(apiState(1, false));
    vi.mocked(updateLearnerContext).mockImplementation(() => save.promise);
    const activityApi = { begin: vi.fn(() => true), end: vi.fn() };
    const { result } = renderHook(() =>
      useLearnerContext({ topicId: 'topic-a', conversationId: 'conversation-a', activity: 'idle', activityApi }),
    );
    await waitFor(() => expect(result.current.preference).not.toBeNull());

    let first!: Promise<void>;
    act(() => {
      first = result.current.setIncludeCv(true);
      void result.current.setIncludeCv(true);
    });
    await act(async () => {
      save.resolve(apiState(2, true));
      await first;
    });

    expect(updateLearnerContext).toHaveBeenCalledTimes(1);
    expect(activityApi.begin).toHaveBeenCalledTimes(1);
  });
});
