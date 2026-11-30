import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import * as client from '../src/api/client';
import type { LabFile } from '../src/api/types';
import { useActivity } from '../src/hooks/useActivity';
import { useUploads } from '../src/hooks/useUploads';
import * as uploads from '../src/uploads';
import {
  activityLedger,
  deferred as deferredValue,
  jsonResponse,
  labFile,
  pendingUntilAborted,
  stubFetch,
  useLedgerActivity,
  type FetchCall,
} from './hookHarness';

const pdf = (name: string) => new File(['%PDF-test'], name, { type: 'application/pdf' });
const deferred = () => {
  let resolve!: (value: never) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<never>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
};

describe('useUploads cancellation', () => {
  beforeEach(() => {
    vi.spyOn(uploads, 'validatePdfs').mockResolvedValue();
  });

  test('topic change aborts the pending request and stops the batch', async () => {
    const pending = deferred();
    const request = vi.spyOn(client, 'api').mockImplementation(() => pending.promise);
    const topicRef = { current: 'a' };
    const setError = vi.fn();
    const appendFile = vi.fn();
    const { result, rerender } = renderHook(
      ({ topic }) => {
        const activity = useActivity();
        return { activity, uploads: useUploads(topic, topicRef, activity.activity, true, activity) };
      },
      { initialProps: { topic: 'a' } },
    );

    let finished!: Promise<void>;
    act(() => {
      finished = result.current.uploads.upload([pdf('one.pdf'), pdf('two.pdf')], 'docling', setError, appendFile);
    });
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    const signal = request.mock.calls[0][2]?.signal;
    expect(signal?.aborted).toBe(false);

    topicRef.current = 'b';
    rerender({ topic: 'b' });
    expect(signal?.aborted).toBe(true);
    expect(result.current.activity.activity).toBe('idle');

    act(() => pending.resolve({} as never));
    await act(async () => finished);
    expect(request).toHaveBeenCalledTimes(1);
    expect(appendFile).not.toHaveBeenCalled();
    expect(setError).toHaveBeenCalledWith('');
  });

  test('a cancelled batch cannot release a newer activity', async () => {
    const pending = deferred();
    vi.spyOn(client, 'api').mockImplementation(() => pending.promise);
    const topicRef = { current: 'a' };
    const { result, rerender } = renderHook(
      ({ topic }) => {
        const activity = useActivity();
        return { activity, uploads: useUploads(topic, topicRef, activity.activity, true, activity) };
      },
      { initialProps: { topic: 'a' } },
    );
    let finished!: Promise<void>;
    act(() => {
      finished = result.current.uploads.upload([pdf('one.pdf')], 'docling', vi.fn(), vi.fn());
    });
    await vi.waitFor(() => expect(client.api).toHaveBeenCalledTimes(1));
    topicRef.current = 'b';
    rerender({ topic: 'b' });
    act(() => expect(result.current.activity.begin('send')).toBe(true));
    act(() => pending.reject(new DOMException('Aborted', 'AbortError')));
    await act(async () => finished);
    expect(result.current.activity.activity).toBe('sending');
  });

  test('same-topic rerender preserves an upload and continues the batch', async () => {
    const first = deferred();
    const request = vi
      .spyOn(client, 'api')
      .mockImplementationOnce(() => first.promise)
      .mockResolvedValue({} as never);
    const topicRef = { current: 'a' };
    const appendFile = vi.fn();
    const { result, rerender, unmount } = renderHook(
      ({ topic }) => {
        const activity = useActivity();
        return { activity, uploads: useUploads(topic, topicRef, activity.activity, true, activity) };
      },
      { initialProps: { topic: 'a' } },
    );
    let finished!: Promise<void>;
    act(() => {
      finished = result.current.uploads.upload([pdf('one.pdf'), pdf('two.pdf')], 'docling', vi.fn(), appendFile);
    });
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    const signal = request.mock.calls[0][2]?.signal;
    rerender({ topic: 'a' });
    expect(signal?.aborted).toBe(false);
    act(() => first.resolve({} as never));
    await act(async () => finished);
    expect(request).toHaveBeenCalledTimes(2);
    expect(appendFile).toHaveBeenCalledTimes(2);
    expect(result.current.activity.activity).toBe('idle');
    unmount();
  });

  test('unmount aborts a pending request', async () => {
    const pending = deferred();
    const request = vi.spyOn(client, 'api').mockImplementation(() => pending.promise);
    const topicRef = { current: 'a' };
    const { result, unmount } = renderHook(() => {
      const activity = useActivity();
      return useUploads('a', topicRef, activity.activity, true, activity);
    });
    let finished!: Promise<void>;
    act(() => {
      finished = result.current.upload([pdf('one.pdf')], 'docling', vi.fn(), vi.fn());
    });
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(1));
    const signal = request.mock.calls[0][2]?.signal;
    unmount();
    expect(signal?.aborted).toBe(true);
    act(() => pending.reject(new DOMException('Aborted', 'AbortError')));
    await finished;
  });
});

const isUpload = (call: FetchCall) => call.method === 'POST' && call.path === '/topics/topic-a/files';

function renderUploads(initial: { topicReady?: boolean } = {}) {
  const ledger = activityLedger();
  const topicRef = { current: 'topic-a' };
  const setError = vi.fn();
  const appendFile = vi.fn<(file: LabFile) => void>();
  const view = renderHook(
    ({ topic, topicReady }: { topic: string; topicReady: boolean }) => {
      const activity = useLedgerActivity(ledger);
      return { activity, uploads: useUploads(topic, topicRef, activity.activity, topicReady, activity) };
    },
    { initialProps: { topic: 'topic-a', topicReady: initial.topicReady ?? true } },
  );
  const start = (files: File[], parser = 'docling') =>
    view.result.current.uploads.upload(files, parser, setError, appendFile);
  return { ...view, ledger, topicRef, setError, appendFile, start };
}

describe('useUploads batches', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  test('validates the whole batch before uploading anything', async () => {
    const { mock } = stubFetch(() => jsonResponse(labFile('unused')));
    const view = renderUploads();

    await act(async () =>
      view.start([pdf('one.pdf'), new File(['notes'], 'notes.txt', { type: 'text/plain' }), pdf('two.pdf')]),
    );

    expect(mock).not.toHaveBeenCalled();
    const message = '“notes.txt” is not a PDF. Choose PDF files to upload.';
    expect(view.setError).toHaveBeenLastCalledWith(message);
    expect(view.result.current.uploads).toMatchObject({ dropFeedback: message, dropBlocked: true });
    expect(view.ledger).toEqual({ begun: ['upload'], ends: 1 });
    expect(view.result.current.activity.activity).toBe('idle');
  });

  test('uploads one file at a time, in order, with the chosen parser, appending each result', async () => {
    const first = deferredValue<Response>();
    const { calls } = stubFetch((call) =>
      calls.filter(isUpload).length === 1 ? first.promise : jsonResponse(labFile('file-two')),
    );
    const view = renderUploads();

    let uploading!: Promise<void>;
    act(() => {
      uploading = view.start([pdf('one.pdf'), pdf('two.pdf')], 'markitdown');
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(view.result.current.activity.activity).toBe('uploading');
    const form = calls[0].body as FormData;
    expect((form.get('file') as File).name).toBe('one.pdf');
    expect(form.get('parser')).toBe('markitdown');

    await act(async () => {
      first.resolve(jsonResponse(labFile('file-one')));
      await uploading;
    });

    expect(calls.map((call) => ((call.body as FormData).get('file') as File).name)).toEqual(['one.pdf', 'two.pdf']);
    expect(view.appendFile.mock.calls.map(([file]) => file.id)).toEqual(['file-one', 'file-two']);
    expect(view.ledger).toEqual({ begun: ['upload'], ends: 1 });
    expect(view.result.current.uploads.dropBlocked).toBe(false);
  });

  test('a server failure stops the remaining files and keeps the results already added', async () => {
    let count = 0;
    const { calls } = stubFetch(() =>
      ++count === 2
        ? jsonResponse({ detail: 'PDF exceeds the upload limit.' }, 413)
        : jsonResponse(labFile(`f${count}`)),
    );
    const view = renderUploads();

    await act(async () => view.start([pdf('one.pdf'), pdf('two.pdf'), pdf('three.pdf')]));

    expect(calls).toHaveLength(2);
    expect(view.appendFile.mock.calls.map(([file]) => file.id)).toEqual(['f1']);
    expect(view.setError).toHaveBeenLastCalledWith('PDF exceeds the upload limit.');
    expect(view.result.current.uploads).toMatchObject({
      dropFeedback: 'PDF exceeds the upload limit.',
      dropBlocked: true,
    });
    expect(view.ledger).toEqual({ begun: ['upload'], ends: 1 });
  });

  test('a topic change seen between files stops the batch without adding the late result', async () => {
    const first = deferredValue<Response>();
    const { calls } = stubFetch(() => first.promise);
    const view = renderUploads();
    let uploading!: Promise<void>;
    act(() => {
      uploading = view.start([pdf('one.pdf'), pdf('two.pdf')]);
    });
    await waitFor(() => expect(calls).toHaveLength(1));

    view.topicRef.current = 'topic-b';
    await act(async () => {
      first.resolve(jsonResponse(labFile('file-one')));
      await uploading;
    });

    expect(calls).toHaveLength(1);
    expect(view.appendFile).not.toHaveBeenCalled();
    expect(view.ledger.ends).toBe(1);
  });

  test.each([
    [
      'a topic that is still loading',
      { topicReady: false },
      'Wait for this topic to finish loading before adding files.',
    ],
    ['another running activity', { busy: true }, 'Finish the current action before adding files.'],
  ])('%s blocks the drop with feedback and no request', async (_case, condition, message) => {
    const { mock } = stubFetch(() => jsonResponse(labFile('unused')));
    const view = renderUploads({ topicReady: !('topicReady' in condition) });
    if ('busy' in condition) {
      act(() => {
        view.result.current.activity.begin('send');
      });
    }

    await act(async () => view.start([pdf('one.pdf')]));

    expect(mock).not.toHaveBeenCalled();
    expect(view.result.current.uploads).toMatchObject({
      uploadBlocked: message,
      dropFeedback: message,
      dropBlocked: true,
    });
    expect(view.ledger.begun).toEqual('busy' in condition ? ['send'] : []);
  });

  test('an empty selection does nothing', async () => {
    const { mock } = stubFetch(() => jsonResponse(labFile('unused')));
    const view = renderUploads();

    await act(async () => view.start([]));
    await act(async () => view.result.current.uploads.upload(null, 'docling', view.setError, view.appendFile));

    expect(mock).not.toHaveBeenCalled();
    expect(view.ledger.begun).toEqual([]);
    expect(view.setError).not.toHaveBeenCalled();
  });

  test('clears the file input after the batch so the same file can be chosen again', async () => {
    stubFetch(() => jsonResponse(labFile('file-one')));
    const view = renderUploads();
    const input = document.createElement('input');
    input.value = 'one.pdf';
    view.result.current.uploads.uploadInput.current = input;

    await act(async () => view.start([pdf('one.pdf')]));

    expect(input.value).toBe('');
  });

  test('drop feedback disappears after six seconds, and a newer message restarts the timer', () => {
    vi.useFakeTimers();
    const view = renderUploads();

    act(() => view.result.current.uploads.showDropFeedback('First message'));
    act(() => vi.advanceTimersByTime(4000));
    act(() => view.result.current.uploads.showDropFeedback('Second message'));
    act(() => vi.advanceTimersByTime(5999));
    expect(view.result.current.uploads.dropFeedback).toBe('Second message');
    act(() => vi.advanceTimersByTime(1));

    expect(view.result.current.uploads.dropFeedback).toBe('');
    expect(vi.getTimerCount()).toBe(0);
  });

  test('dispose clears the feedback timer, aborts the batch and releases the activity once', async () => {
    const { calls } = stubFetch((call) => pendingUntilAborted(call.signal));
    const view = renderUploads();
    let uploading!: Promise<void>;
    act(() => {
      uploading = view.start([pdf('one.pdf'), pdf('two.pdf')]);
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    vi.useFakeTimers();
    act(() => view.result.current.uploads.showDropFeedback('Shown while uploading'));
    expect(vi.getTimerCount()).toBe(1);

    act(() => view.result.current.uploads.dispose());

    expect(vi.getTimerCount()).toBe(0);
    expect(calls[0].signal?.aborted).toBe(true);
    expect(view.result.current.activity.activity).toBe('idle');
    vi.useRealTimers();
    await act(async () => uploading);
    expect(calls).toHaveLength(1);
    expect(view.ledger).toEqual({ begun: ['upload'], ends: 1 });
  });
});
