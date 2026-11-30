import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import type { LabFile } from '../src/api/types';
import { useFilePreview } from '../src/hooks/useFilePreview';
import { deferred, jsonResponse, labFile, pendingUntilAborted, stubFetch } from './hookHarness';

type PreviewProps = { topic: string; preview: LabFile | null; tab: 'markdown' | 'original' };

const fileA = labFile('file-a');
const fileB = labFile('file-b');

function renderPreview(initialProps: PreviewProps) {
  return renderHook((props: PreviewProps) => useFilePreview(props.topic, props.preview, props.tab), {
    initialProps,
  });
}

describe('useFilePreview', () => {
  test('loads the selected file Markdown for the Markdown tab', async () => {
    const { calls } = stubFetch(() => jsonResponse({ markdown: '# Paper A' }));
    const view = renderPreview({ topic: 'topic-a', preview: null, tab: 'markdown' });

    view.rerender({ topic: 'topic-a', preview: fileA, tab: 'markdown' });
    expect(view.result.current.previewLoading).toBe(true);
    await waitFor(() => expect(view.result.current.previewLoading).toBe(false));

    expect(calls.map((call) => call.path)).toEqual(['/topics/topic-a/files/file-a/markdown']);
    expect(view.result.current).toEqual({ markdown: '# Paper A', previewLoading: false, previewError: '' });
  });

  test('reports loading while the first request is pending when mounted with a file already open', async () => {
    const response = deferred<Response>();
    stubFetch(() => response.promise);
    const { result } = renderPreview({ topic: 'topic-a', preview: fileA, tab: 'markdown' });

    expect(result.current.previewLoading).toBe(true);
    await act(async () => response.resolve(jsonResponse({ markdown: '# Paper A' })));
    expect(result.current).toEqual({ markdown: '# Paper A', previewLoading: false, previewError: '' });
  });

  test.each([
    ['the original tab', { topic: 'topic-a', preview: fileA, tab: 'original' }],
    ['no file', { topic: 'topic-a', preview: null, tab: 'markdown' }],
    ['no topic', { topic: '', preview: fileA, tab: 'markdown' }],
  ] satisfies [string, PreviewProps][])('requests nothing for %s', (_case, props) => {
    const { mock } = stubFetch(() => jsonResponse({ markdown: 'unused' }));
    const { result } = renderPreview(props);

    expect(mock).not.toHaveBeenCalled();
    expect(result.current).toEqual({ markdown: '', previewLoading: false, previewError: '' });
  });

  test('switching files aborts the old request and ignores its late Markdown', async () => {
    const first = deferred<Response>();
    const { calls } = stubFetch((call) =>
      call.path.includes('file-a') ? first.promise : jsonResponse({ markdown: '# Paper B' }),
    );
    const view = renderPreview({ topic: 'topic-a', preview: fileA, tab: 'markdown' });
    await waitFor(() => expect(calls).toHaveLength(1));

    view.rerender({ topic: 'topic-a', preview: fileB, tab: 'markdown' });
    expect(calls[0].signal?.aborted).toBe(true);
    await waitFor(() => expect(view.result.current.markdown).toBe('# Paper B'));
    await act(async () => first.resolve(jsonResponse({ markdown: '# Late Paper A' })));

    expect(view.result.current).toEqual({ markdown: '# Paper B', previewLoading: false, previewError: '' });
  });

  test('a failure from the previous file is not shown for the newly selected file', async () => {
    const first = deferred<Response>();
    const second = deferred<Response>();
    stubFetch((call) => (call.path.includes('file-a') ? first.promise : second.promise));
    const view = renderPreview({ topic: 'topic-a', preview: fileA, tab: 'markdown' });

    view.rerender({ topic: 'topic-a', preview: fileB, tab: 'markdown' });
    await act(async () => first.resolve(jsonResponse({ detail: 'Markdown for A is missing.' }, 404)));

    expect(view.result.current).toEqual({ markdown: '', previewLoading: true, previewError: '' });
    await act(async () => second.resolve(jsonResponse({ markdown: '# Paper B' })));
    expect(view.result.current).toEqual({ markdown: '# Paper B', previewLoading: false, previewError: '' });
  });

  test('a failed load is reported and cleared when the user opens another tab or file', async () => {
    stubFetch((call) =>
      call.path.includes('file-a')
        ? jsonResponse({ detail: 'Markdown for A is missing.' }, 404)
        : jsonResponse({ markdown: '# Paper B' }),
    );
    const view = renderPreview({ topic: 'topic-a', preview: fileA, tab: 'markdown' });
    await waitFor(() => expect(view.result.current.previewError).toBe('Markdown for A is missing.'));
    expect(view.result.current.previewLoading).toBe(false);

    view.rerender({ topic: 'topic-a', preview: fileA, tab: 'original' });
    expect(view.result.current).toEqual({ markdown: '', previewLoading: false, previewError: '' });

    view.rerender({ topic: 'topic-a', preview: fileB, tab: 'markdown' });
    await waitFor(() => expect(view.result.current.markdown).toBe('# Paper B'));
    expect(view.result.current.previewError).toBe('');
  });

  test('switching to the original tab aborts a pending Markdown request', async () => {
    const { calls } = stubFetch((call) => pendingUntilAborted(call.signal));
    const view = renderPreview({ topic: 'topic-a', preview: fileA, tab: 'markdown' });
    await waitFor(() => expect(calls).toHaveLength(1));

    view.rerender({ topic: 'topic-a', preview: fileA, tab: 'original' });

    expect(calls[0].signal?.aborted).toBe(true);
    expect(view.result.current.previewLoading).toBe(false);
  });

  test('unmount aborts a pending Markdown request', async () => {
    const { calls } = stubFetch((call) => pendingUntilAborted(call.signal));
    const view = renderPreview({ topic: 'topic-a', preview: fileA, tab: 'markdown' });
    await waitFor(() => expect(calls).toHaveLength(1));

    view.unmount();

    expect(calls[0].signal?.aborted).toBe(true);
  });
});
