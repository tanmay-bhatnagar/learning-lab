import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import contract from './fixtures/document-summary-import-contract.json';
import mapFixture from './fixtures/documentMapApi.json';
import { documentMapSchema, savedSummarySchema, type SummaryImportResponse } from '../src/api/documentMap';
import type { MessageVersioning } from '../src/state/messageReprocessing';
import { useSectionSummary } from '../src/hooks/useSectionSummary';

const selection: MessageVersioning = {
  session_revision: 'a'.repeat(64),
  active_path_id: '11111111-1111-4111-8111-111111111111',
  paths: [{ id: '11111111-1111-4111-8111-111111111111', message_ids: ['22222222-2222-4222-8222-222222222222'] }],
  versions: [],
};

const mapBase = documentMapSchema.parse(mapFixture.build_response.map);
const savedSummary = savedSummarySchema.parse({
  ...contract.summary,
  revision: mapBase.revision,
  section_id: mapBase.sections[0].id,
  section_title: mapBase.sections[0].title,
});
const map = {
  ...mapBase,
  sections: [{ ...mapBase.sections[0], last_summary: savedSummary }],
};
const importedMessage: SummaryImportResponse['message'] = {
  ...contract.import.message,
  role: 'user',
  id: '22222222-2222-4222-8222-222222222222',
  summary_import: {
    ...contract.import.message.summary_import,
    schema_version: 1,
    file_id: 'synthetic-paper',
    revision: savedSummary.revision,
    section_id: savedSummary.section_id,
    summary_id: savedSummary.id,
  },
};
const importedResult: SummaryImportResponse = {
  ...contract.import,
  message: importedMessage,
  messages: [importedMessage],
  session_revision: 'b'.repeat(64),
  active_path_id: selection.active_path_id!,
  paths: [{ id: selection.active_path_id!, message_ids: [importedMessage.id!] }],
  versions: [],
};

function options(onImported: (conversationId: string, result: SummaryImportResponse) => void | Promise<void>) {
  return {
    topic: 'topic-a',
    fileId: 'synthetic-paper',
    map,
    conversationId: 'default',
    conversationTitle: 'Main chat',
    contextLimit: 8192,
    think: false,
    activity: 'idle' as const,
    activityApi: { begin: vi.fn(() => true), end: vi.fn() },
    reloadMap: vi.fn(),
    onImported,
  };
}

afterEach(() => vi.unstubAllGlobals());

describe('useSectionSummary', () => {
  test('unmounting an active generation does not reload its map', async () => {
    const fetchMock = vi.fn<typeof fetch>(
      (_input, init) =>
        new Promise<Response>((_resolve, reject) => {
          const signal = init?.signal;
          signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const props = {
      ...options(vi.fn()),
      model: { id: 'synthetic-model', name: 'Synthetic', thinking: { type: 'none' as const } },
    };
    const { result, unmount } = renderHook(() => useSectionSummary(props));
    act(() => result.current.selectSection(map.sections[0].id));
    await waitFor(() => expect(result.current.view?.summary).toEqual(savedSummary));

    act(() => {
      void result.current.generate();
    });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    unmount();
    await waitFor(() => expect(fetchMock.mock.calls[0]?.[1]?.signal?.aborted).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(props.reloadMap).not.toHaveBeenCalled();
  });

  test('stopping a mounted generation reloads its map once', async () => {
    const fetchMock = vi.fn<typeof fetch>(
      (_input, init) =>
        new Promise<Response>((_resolve, reject) => {
          const signal = init?.signal;
          signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const props = {
      ...options(vi.fn()),
      model: { id: 'synthetic-model', name: 'Synthetic', thinking: { type: 'none' as const } },
    };
    const { result } = renderHook(() => useSectionSummary(props));
    act(() => result.current.selectSection(map.sections[0].id));
    await waitFor(() => expect(result.current.view?.summary).toEqual(savedSummary));
    act(() => {
      void result.current.generate();
    });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    await act(async () => result.current.stop());

    expect(props.reloadMap).toHaveBeenCalledTimes(1);
  });

  test('sends the captured path and awaits canonical conversation adoption', async () => {
    const fetchMock = vi.fn().mockResolvedValue(Response.json(importedResult));
    vi.stubGlobal('fetch', fetchMock);
    let finishAdoption: (() => void) | undefined;
    const onImported = vi.fn(() => new Promise<void>((resolve) => (finishAdoption = resolve)));
    const props = { ...options(onImported), selection };
    const { result } = renderHook(() => useSectionSummary(props));
    act(() => result.current.selectSection(map.sections[0].id));
    await waitFor(() => expect(result.current.view?.summary).toEqual(savedSummary));

    let task: Promise<void> | undefined;
    act(() => {
      task = result.current.addToConversation();
    });
    await waitFor(() => expect(onImported).toHaveBeenCalledTimes(1));

    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toMatchObject({
      path_id: selection.active_path_id,
      session_revision: selection.session_revision,
    });
    expect(onImported).toHaveBeenCalledWith('default', importedResult);
    expect(props.activityApi.end).not.toHaveBeenCalled();
    await act(async () => {
      finishAdoption?.();
      await task;
    });
    expect(props.activityApi.end).toHaveBeenCalledTimes(1);
  });

  test('aborts an import when the selected path revision changes', async () => {
    let resolveResponse: ((response: Response) => void) | undefined;
    const fetchMock = vi.fn<typeof fetch>();
    fetchMock.mockImplementation(() => new Promise<Response>((resolve) => (resolveResponse = resolve)));
    vi.stubGlobal('fetch', fetchMock);
    const onImported = vi.fn();
    const props = options(onImported);
    const { result, rerender } = renderHook((current) => useSectionSummary(current), {
      initialProps: { ...props, selection },
    });
    act(() => result.current.selectSection(map.sections[0].id));
    await waitFor(() => expect(result.current.view?.summary).toEqual(savedSummary));
    act(() => {
      void result.current.addToConversation();
    });

    rerender({ ...props, selection: { ...selection, session_revision: 'c'.repeat(64) } });
    await waitFor(() => expect(fetchMock.mock.calls[0]?.[1]?.signal?.aborted).toBe(true));
    await act(async () => resolveResponse?.(Response.json(importedResult)));

    expect(onImported).not.toHaveBeenCalled();
  });

  test('rejects a validly shaped response for another saved summary', async () => {
    const mismatchedResult: SummaryImportResponse = {
      ...importedResult,
      message: {
        ...importedMessage,
        summary_import: { ...importedMessage.summary_import, summary_id: 'another-summary' },
      },
      messages: [
        {
          ...importedMessage,
          summary_import: { ...importedMessage.summary_import, summary_id: 'another-summary' },
        },
      ],
    };
    const fetchMock = vi.fn().mockResolvedValue(Response.json(mismatchedResult));
    vi.stubGlobal('fetch', fetchMock);
    const onImported = vi.fn();
    const { result } = renderHook(() => useSectionSummary({ ...options(onImported), selection }));
    act(() => result.current.selectSection(map.sections[0].id));
    await waitFor(() => expect(result.current.view?.summary).toEqual(savedSummary));

    await act(async () => result.current.addToConversation());

    expect(onImported).not.toHaveBeenCalled();
    expect(result.current.notice).toMatch(/different summary or conversation/i);
  });
});
