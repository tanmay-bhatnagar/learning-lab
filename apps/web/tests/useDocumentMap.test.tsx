import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import mapFixture from './fixtures/documentMapApi.json';
import { documentMapResponseSchema } from '../src/api/documentMap';
import type { LabFile } from '../src/api/types';
import { useDocumentMap } from '../src/hooks/useDocumentMap';
import {
  activityLedger,
  deferred,
  jsonResponse,
  labFile,
  pendingUntilAborted,
  stubFetch,
  useLedgerActivity,
  type FetchCall,
} from './hookHarness';

const files = [labFile('file-a'), labFile('file-b')];
const readyMap = documentMapResponseSchema.parse(mapFixture.build_response);
const notBuilt = { status: 'not_built', map: null };

type MapProps = { topic: string; files: LabFile[]; enabled: boolean };

function renderMap(initial: Partial<MapProps> = {}) {
  const ledger = activityLedger();
  const view = renderHook(
    (props: MapProps) => {
      const activity = useLedgerActivity(ledger);
      return { map: useDocumentMap(props.topic, props.files, props.enabled, activity.activity, activity), activity };
    },
    { initialProps: { topic: 'topic-a', files, enabled: true, ...initial } },
  );
  return { ...view, ledger };
}

const mapPath = (topic: string, file: string) => `/topics/${topic}/files/${file}/map`;
const reads = (calls: FetchCall[]) => calls.filter((call) => call.method === 'GET');

describe('useDocumentMap reads', () => {
  test('reads the saved outline only once the map is enabled for a listed file', async () => {
    const { calls } = stubFetch(() => jsonResponse(mapFixture.build_response));
    const view = renderMap({ enabled: false });

    act(() => view.result.current.map.setFileId('file-a'));
    expect(calls).toHaveLength(0);
    act(() => view.result.current.map.setFileId('file-unlisted'));
    view.rerender({ topic: 'topic-a', files, enabled: true });
    expect(calls).toHaveLength(0);

    act(() => view.result.current.map.setFileId('file-a'));
    await waitFor(() => expect(view.result.current.map.state.loading).toBe(false));

    expect(calls.map((call) => [call.method, call.path])).toEqual([['GET', mapPath('topic-a', 'file-a')]]);
    expect(view.result.current.map.state).toEqual({
      topic: 'topic-a',
      fileId: 'file-a',
      response: readyMap,
      loading: false,
      error: '',
    });
  });

  test('switching files aborts the old read and ignores its late response', async () => {
    const first = deferred<Response>();
    const { calls } = stubFetch((call) => (call.path.includes('file-a') ? first.promise : jsonResponse(notBuilt)));
    const view = renderMap();
    act(() => view.result.current.map.setFileId('file-a'));
    await waitFor(() => expect(calls).toHaveLength(1));

    act(() => view.result.current.map.setFileId('file-b'));
    expect(calls[0].signal?.aborted).toBe(true);
    await waitFor(() => expect(view.result.current.map.state.response?.status).toBe('not_built'));
    await act(async () => first.resolve(jsonResponse(mapFixture.build_response)));

    expect(view.result.current.map.state).toMatchObject({ fileId: 'file-b', response: notBuilt, error: '' });
  });

  test('a failed read is shown, and an explicit reload recovers and clears the error', async () => {
    let fail = true;
    stubFetch(() =>
      fail ? jsonResponse({ detail: 'Saved map is corrupt.' }, 500) : jsonResponse(mapFixture.build_response),
    );
    const view = renderMap();
    act(() => view.result.current.map.setFileId('file-a'));
    await waitFor(() => expect(view.result.current.map.state.error).toBe('Saved map is corrupt.'));
    expect(view.result.current.map.state.loading).toBe(false);

    fail = false;
    act(() => view.result.current.map.reload());
    await waitFor(() => expect(view.result.current.map.state.response).toEqual(readyMap));
    expect(view.result.current.map.state.error).toBe('');
  });

  test('a reload keeps the current outline visible while it loads', async () => {
    const second = deferred<Response>();
    let requests = 0;
    stubFetch(() => (++requests === 1 ? jsonResponse(mapFixture.build_response) : second.promise));
    const view = renderMap();
    act(() => view.result.current.map.setFileId('file-a'));
    await waitFor(() => expect(view.result.current.map.state.response).toEqual(readyMap));

    act(() => view.result.current.map.reload());
    expect(view.result.current.map.state).toMatchObject({ response: readyMap, loading: true });
    await act(async () => second.resolve(jsonResponse(notBuilt)));
    expect(view.result.current.map.state).toMatchObject({ response: notBuilt, loading: false });
  });

  test('disabling the map aborts an in-flight read', async () => {
    const { calls } = stubFetch((call) => pendingUntilAborted(call.signal));
    const view = renderMap();
    act(() => view.result.current.map.setFileId('file-a'));
    await waitFor(() => expect(calls).toHaveLength(1));

    view.rerender({ topic: 'topic-a', files, enabled: false });

    expect(calls[0].signal?.aborted).toBe(true);
  });

  test('a topic change aborts the read, clears the selection and hides the old outline', async () => {
    const first = deferred<Response>();
    const { calls } = stubFetch(() => first.promise);
    const view = renderMap();
    act(() => view.result.current.map.setFileId('file-a'));
    await waitFor(() => expect(calls).toHaveLength(1));

    view.rerender({ topic: 'topic-b', files, enabled: true });
    expect(calls[0].signal?.aborted).toBe(true);
    await act(async () => first.resolve(jsonResponse(mapFixture.build_response)));

    expect(view.result.current.map.fileId).toBe('');
    expect(view.result.current.map.state).toEqual({ topic: '', fileId: '', response: null, loading: false, error: '' });
    expect(reads(calls)).toHaveLength(1);
  });

  test('unmount aborts an in-flight read', async () => {
    const { calls } = stubFetch((call) => pendingUntilAborted(call.signal));
    const view = renderMap();
    act(() => view.result.current.map.setFileId('file-a'));
    await waitFor(() => expect(calls).toHaveLength(1));

    view.unmount();

    expect(calls[0].signal?.aborted).toBe(true);
  });
});

describe('useDocumentMap builds', () => {
  async function readyView(build: (call: FetchCall) => Promise<Response> | Response) {
    const served = stubFetch((call) => (call.method === 'POST' ? build(call) : jsonResponse(notBuilt)));
    const view = renderMap();
    act(() => view.result.current.map.setFileId('file-a'));
    await waitFor(() => expect(view.result.current.map.state.response).toEqual(notBuilt));
    return { ...view, ...served };
  }

  test('an explicit build posts once under the buildingMap activity and adopts the built outline', async () => {
    const response = deferred<Response>();
    const view = await readyView(() => response.promise);

    let building!: Promise<void>;
    act(() => {
      building = view.result.current.map.build();
    });
    expect(view.result.current.activity.activity).toBe('buildingMap');
    expect(view.result.current.map.state).toMatchObject({ response: notBuilt, loading: true });

    await act(async () => {
      response.resolve(jsonResponse(mapFixture.build_response));
      await building;
    });

    expect(view.calls.filter((call) => call.method === 'POST').map((call) => call.path)).toEqual([
      mapPath('topic-a', 'file-a'),
    ]);
    expect(view.result.current.map.state).toMatchObject({ response: readyMap, loading: false, error: '' });
    expect(view.ledger).toEqual({ begun: ['buildMap'], ends: 1 });
  });

  test('a failed build keeps the previous outline state and shows the error', async () => {
    const view = await readyView(() => jsonResponse({ detail: 'Extraction is not ready.' }, 409));

    await act(async () => view.result.current.map.build());

    expect(view.result.current.map.state).toMatchObject({
      response: notBuilt,
      loading: false,
      error: 'Extraction is not ready.',
    });
    expect(view.ledger).toEqual({ begun: ['buildMap'], ends: 1 });
  });

  test('a same-tick second build cannot start a second request', async () => {
    const response = deferred<Response>();
    const view = await readyView(() => response.promise);

    let first!: Promise<void>;
    let second!: Promise<void>;
    act(() => {
      first = view.result.current.map.build();
      second = view.result.current.map.build();
    });
    await act(async () => {
      response.resolve(jsonResponse(mapFixture.build_response));
      await Promise.all([first, second]);
    });

    expect(view.calls.filter((call) => call.method === 'POST')).toHaveLength(1);
    expect(view.ledger.begun).toEqual(['buildMap']);
  });

  test('another running activity blocks a build', async () => {
    const view = await readyView(() => jsonResponse(mapFixture.build_response));
    act(() => {
      view.result.current.activity.begin('send');
    });

    await act(async () => view.result.current.map.build());

    expect(view.calls.filter((call) => call.method === 'POST')).toHaveLength(0);
  });

  test('a topic switch during a build aborts it, ignores its result and still releases the activity once', async () => {
    const response = deferred<Response>();
    const view = await readyView(() => response.promise);
    let building!: Promise<void>;
    act(() => {
      building = view.result.current.map.build();
    });
    const post = view.calls.find((call) => call.method === 'POST');

    view.rerender({ topic: 'topic-b', files, enabled: true });
    expect(post?.signal?.aborted).toBe(true);
    await act(async () => {
      response.resolve(jsonResponse(mapFixture.build_response));
      await building;
    });

    expect(view.result.current.map.state.response).toBeNull();
    expect(view.ledger).toEqual({ begun: ['buildMap'], ends: 1 });
    expect(view.result.current.activity.activity).toBe('idle');
  });
});
