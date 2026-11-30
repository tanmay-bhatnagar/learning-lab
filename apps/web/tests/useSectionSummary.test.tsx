import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import contract from './fixtures/document-summary-import-contract.json';
import mapFixture from './fixtures/documentMapApi.json';
import { documentMapSchema, savedSummarySchema, type SummaryImportResponse } from '../src/api/documentMap';
import type { MessageVersioning } from '../src/state/messageReprocessing';
import { useSectionSummary } from '../src/hooks/useSectionSummary';
import { activityLedger, deferred, jsonResponse, ndjsonResponse, stubFetch, useLedgerActivity } from './hookHarness';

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

const model = { id: 'synthetic-model', name: 'Synthetic', thinking: { type: 'none' as const } };
const sectionId = map.sections[0].id;
const childId = map.sections[0].children[0].id;

function attempt(id: string, status: 'generating' | 'completed', section = sectionId) {
  return {
    id,
    revision: map.revision,
    section_id: section,
    status,
    started_at: '2026-10-13T10:00:00Z',
    finished_at: status === 'completed' ? '2026-10-13T10:01:00Z' : null,
    model: model.id,
    context_limit: 8192,
    think: false,
    policy_sha256: 'c'.repeat(64),
    prompt_version: 'section-summary-v1' as const,
    source_sha256: 'd'.repeat(64),
    prompt_context: {},
    content: status === 'completed' ? 'A fresh summary.' : '',
    error: null,
  };
}

const started = (id: string, section = sectionId) => ({
  type: 'started',
  attempt_id: id,
  revision: map.revision,
  section_id: section,
  attempt: attempt(id, 'generating', section),
});
const done = (id: string) => ({
  type: 'done',
  attempt_id: id,
  summary: { ...savedSummary, id, content: 'A fresh summary.' },
  attempt: attempt(id, 'completed'),
});

type SummaryProps = Parameters<typeof useSectionSummary>[0];

function renderSummary(overrides: Partial<SummaryProps> = {}) {
  const ledger = activityLedger();
  const reloadMap = vi.fn();
  const onImported = vi.fn();
  const view = renderHook(
    (props: Partial<SummaryProps>) => {
      const activity = useLedgerActivity(ledger);
      return useSectionSummary({
        ...options(onImported),
        model,
        reloadMap,
        ...props,
        activity: props.activity ?? activity.activity,
        activityApi: activity,
      });
    },
    { initialProps: overrides },
  );
  return { ...view, ledger, reloadMap, onImported };
}

const isSummary = (call: { method: string; path: string }) => call.method === 'POST' && call.path.endsWith('/summary');

describe('useSectionSummary generation', () => {
  test('streams the section summary under the generating activity and reloads the map once', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const { result, ledger, reloadMap } = renderSummary();
    act(() => result.current.selectSection(sectionId));

    let generation!: Promise<void>;
    act(() => {
      generation = result.current.generate();
    });
    expect(result.current.running).toBe(true);
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toMatchObject({
      method: 'POST',
      body: { revision: map.revision, model: 'synthetic-model', context_limit: 8192, think: false },
    });
    expect(calls[0].path).toContain(`/sections/${sectionId}/summary`);

    await act(async () => {
      stream.send(started('attempt-new'));
      stream.send({ type: 'token', attempt_id: 'attempt-new', text: 'A fresh ' });
    });
    await waitFor(() => expect(result.current.view?.content).toBe('A fresh '));
    await act(async () => {
      stream.send(done('attempt-new'));
      await generation;
    });

    expect(result.current.view?.summary?.id).toBe('attempt-new');
    expect(result.current).toMatchObject({ running: false, notice: '' });
    expect(reloadMap).toHaveBeenCalledOnce();
    expect(ledger).toEqual({ begun: ['generateSummary'], ends: 1 });
  });

  test('an error event is shown as the notice and still reloads the map', async () => {
    const stream = ndjsonResponse();
    stubFetch(() => stream.response);
    const { result, ledger, reloadMap } = renderSummary();
    act(() => result.current.selectSection(sectionId));

    let generation!: Promise<void>;
    act(() => {
      generation = result.current.generate();
    });
    await act(async () => {
      stream.send(started('attempt-new'));
      stream.send({ type: 'error', attempt_id: 'attempt-new', message: 'The model stopped responding.' });
      await generation;
    });

    expect(result.current.notice).toBe('The model stopped responding.');
    expect(result.current.view?.summary).toEqual(savedSummary);
    expect(reloadMap).toHaveBeenCalledOnce();
    expect(ledger.ends).toBe(1);
  });

  test('a refused request shows its detail on the section', async () => {
    stubFetch(() => jsonResponse({ detail: 'The document map changed. Rebuild it first.' }, 409));
    const { result, ledger } = renderSummary();
    act(() => result.current.selectSection(sectionId));

    await act(async () => result.current.generate());

    expect(result.current.notice).toBe('The document map changed. Rebuild it first.');
    expect(result.current.view?.error).toBe('The document map changed. Rebuild it first.');
    expect(ledger.ends).toBe(1);
  });

  test('a file change aborts the generation and ignores its late events', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const { result, rerender, ledger, reloadMap } = renderSummary();
    act(() => result.current.selectSection(sectionId));
    let generation!: Promise<void>;
    act(() => {
      generation = result.current.generate();
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    await act(async () => stream.send(started('attempt-new')));

    rerender({ fileId: 'other-paper' });
    expect(calls[0].signal?.aborted).toBe(true);
    await act(async () => {
      stream.send({ type: 'error', attempt_id: 'attempt-new', message: 'Old file failed.' });
      await generation;
    });

    expect(result.current).toMatchObject({ view: null, sectionId: '', notice: '', running: false });
    expect(reloadMap).not.toHaveBeenCalled();
    expect(ledger.ends).toBe(1);
  });

  test('a generation keeps running across a section switch without touching the other section', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const { result, reloadMap } = renderSummary();
    act(() => result.current.selectSection(sectionId));
    let generation!: Promise<void>;
    act(() => {
      generation = result.current.generate();
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    await act(async () => stream.send(started('attempt-new')));

    act(() => result.current.selectSection(childId));
    await act(async () => {
      stream.send({ type: 'token', attempt_id: 'attempt-new', text: 'Methods text' });
      stream.send({ type: 'error', attempt_id: 'attempt-new', message: 'Methods failed.' });
      await generation;
    });

    expect(calls[0].signal?.aborted).toBe(false);
    expect(result.current.view).toMatchObject({ sectionId: childId, content: '', error: '' });
    expect(result.current.notice).toBe('');
    expect(reloadMap).toHaveBeenCalledOnce();
  });

  test('a same-tick second generate sends one request, and a busy workspace sends none', async () => {
    const stream = ndjsonResponse();
    const { calls } = stubFetch(() => stream.response);
    const { result, rerender } = renderSummary();
    act(() => result.current.selectSection(sectionId));

    let first!: Promise<void>;
    act(() => {
      first = result.current.generate();
      void result.current.generate();
    });
    await act(async () => {
      stream.send(done('attempt-new'));
      await first;
    });
    expect(calls.filter(isSummary)).toHaveLength(1);

    rerender({ activity: 'uploading' });
    await act(async () => result.current.generate());
    expect(calls.filter(isSummary)).toHaveLength(1);
  });
});

describe('useSectionSummary imports', () => {
  test('a failed import shows its detail and releases the activity', async () => {
    stubFetch(() => jsonResponse({ detail: 'Conversation history changed. Reload it first.' }, 409));
    const { result, ledger, onImported } = renderSummary();
    act(() => result.current.selectSection(sectionId));
    await waitFor(() => expect(result.current.view?.summary).toEqual(savedSummary));

    await act(async () => result.current.addToConversation());

    expect(result.current.notice).toBe('Conversation history changed. Reload it first.');
    expect(onImported).not.toHaveBeenCalled();
    expect(ledger).toEqual({ begun: ['importSummary'], ends: 1 });
  });

  test('a same-tick second import sends one request', async () => {
    const response = deferred<Response>();
    const { calls } = stubFetch(() => response.promise);
    const { result, onImported } = renderSummary({ selection });
    act(() => result.current.selectSection(sectionId));
    await waitFor(() => expect(result.current.view?.summary).toEqual(savedSummary));

    let first!: Promise<void>;
    act(() => {
      first = result.current.addToConversation();
      void result.current.addToConversation();
    });
    expect(result.current.importing).toBe(true);
    await act(async () => {
      response.resolve(Response.json(importedResult));
      await first;
    });

    expect(calls).toHaveLength(1);
    expect(onImported).toHaveBeenCalledOnce();
    expect(result.current.notice).toBe('Added to “Main chat”.');
  });

  test('unmount aborts an in-flight import and skips adoption', async () => {
    const response = deferred<Response>();
    const { calls } = stubFetch(() => response.promise);
    const { result, unmount, ledger, onImported } = renderSummary();
    act(() => result.current.selectSection(sectionId));
    await waitFor(() => expect(result.current.view?.summary).toEqual(savedSummary));
    let task!: Promise<void>;
    act(() => {
      task = result.current.addToConversation();
    });

    unmount();
    expect(calls[0].signal?.aborted).toBe(true);
    await act(async () => {
      response.resolve(Response.json(importedResult));
      await task;
    });

    expect(onImported).not.toHaveBeenCalled();
    expect(ledger.ends).toBe(1);
  });
});
