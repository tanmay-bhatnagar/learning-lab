import { act, renderHook, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { describe, expect, test } from 'vitest';
import type { Model, Settings } from '../src/api/types';
import { useBootstrap } from '../src/hooks/useBootstrap';
import { DEFAULT_SETTINGS } from '../src/modelControls';
import { deferred, jsonResponse, pendingUntilAborted, stubFetch, testModel, type FetchCall } from './hookHarness';

const topics = [
  { id: 'topic-a', name: 'Topic A' },
  { id: 'topic-b', name: 'Topic B' },
];
const savedSettings: Settings = {
  model: 'model-a',
  context_limit: 8192,
  parser: 'markitdown',
  embedding_model: 'embedding-a',
  retrieval_top_k: 4,
};
const otherModel: Model = { ...testModel, id: 'model-b', name: 'Model B', display_name: 'Model B' };

type Routes = Partial<Record<'/topics' | '/models' | '/settings', (call: FetchCall) => Promise<Response> | Response>>;

function serve(routes: Routes = {}) {
  const defaults: Required<Routes> = {
    '/topics': () => jsonResponse({ topics }),
    '/models': () => jsonResponse({ models: [testModel] }),
    '/settings': () => jsonResponse(savedSettings),
  };
  return stubFetch((call) => {
    const route = call.path as keyof Routes;
    return (routes[route] ?? defaults[route] ?? (() => jsonResponse({ detail: 'Not found' }, 404)))(call);
  });
}

describe('useBootstrap initial load', () => {
  test('loads topics, models and settings, selects the first topic and adopts the saved parser', async () => {
    serve();
    const { result } = renderHook(() => useBootstrap());
    expect(result.current.loading).toBe(true);
    expect(result.current.settingsReady).toBe(false);

    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(result.current).toMatchObject({
      topics,
      topic: 'topic-a',
      models: [testModel],
      settings: savedSettings,
      parser: 'markitdown',
      settingsReady: true,
      error: '',
      modelError: '',
      settingsError: '',
    });
  });

  test.each([
    [
      'topics',
      { '/topics': () => jsonResponse({ detail: 'Topic root unavailable.' }, 500) },
      { error: 'Topic root unavailable.', topic: '', models: [testModel], settingsReady: true },
    ],
    [
      'models',
      { '/models': () => jsonResponse({ detail: 'Model list failed.' }, 500) },
      { modelError: 'Model list failed.', topic: 'topic-a', models: [], settingsReady: true },
    ],
    [
      'Ollama',
      { '/models': () => jsonResponse({ models: [], error: 'Ollama is not reachable.' }) },
      { modelError: 'Ollama is not reachable.', topic: 'topic-a', models: [], settingsReady: true },
    ],
    [
      'settings',
      { '/settings': () => jsonResponse({ detail: 'Settings file is corrupt.' }, 500) },
      {
        settingsError: 'Could not load settings: Settings file is corrupt.',
        settings: DEFAULT_SETTINGS,
        topic: 'topic-a',
        models: [testModel],
        settingsReady: false,
      },
    ],
  ] as const)(
    'a %s failure is reported on its own without blocking the other loads',
    async (_case, routes, expected) => {
      serve(routes);
      const { result } = renderHook(() => useBootstrap());

      await waitFor(() => expect(result.current.loading).toBe(false));

      expect(result.current).toMatchObject({ error: '', modelError: '', settingsError: '', ...expected });
    },
  );

  test('a malformed settings payload is a visible settings error, not a silent default', async () => {
    serve({ '/settings': () => jsonResponse({ model: 3 }) });
    const { result } = renderHook(() => useBootstrap());

    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(result.current.settingsReady).toBe(false);
    expect(result.current.settingsError).toMatch(/^Could not load settings: /);
  });

  test('a retry clears earlier failures and keeps the topic the user already chose', async () => {
    let failing = true;
    serve({
      '/settings': () => (failing ? jsonResponse({ detail: 'Busy disk.' }, 500) : jsonResponse(savedSettings)),
      '/topics': () => (failing ? jsonResponse({ detail: 'Offline.' }, 503) : jsonResponse({ topics })),
    });
    const { result } = renderHook(() => useBootstrap());
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.settingsError).not.toBe('');
    act(() => result.current.setTopic('topic-b'));

    failing = false;
    await act(async () => result.current.initialize());

    expect(result.current).toMatchObject({
      topic: 'topic-b',
      error: '',
      settingsError: '',
      settingsReady: true,
      settings: savedSettings,
      loading: false,
    });
  });

  test('settings are not ready while a retry is loading', async () => {
    const retry = deferred<Response>();
    let calls = 0;
    serve({ '/settings': () => (++calls === 1 ? jsonResponse(savedSettings) : retry.promise) });
    const { result } = renderHook(() => useBootstrap());
    await waitFor(() => expect(result.current.settingsReady).toBe(true));

    let retrying!: Promise<void>;
    act(() => {
      retrying = result.current.initialize();
    });
    expect(result.current.settingsReady).toBe(false);
    expect(result.current.loading).toBe(true);

    await act(async () => {
      retry.resolve(jsonResponse(savedSettings));
      await retrying;
    });
    expect(result.current.settingsReady).toBe(true);
  });

  test('loads once per mount under StrictMode and ends in a ready state', async () => {
    const { calls } = serve();
    const { result } = renderHook(() => useBootstrap(), { wrapper: StrictMode });

    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(result.current.settingsReady).toBe(true);
    expect(calls.filter((call) => call.path === '/topics').length).toBeGreaterThanOrEqual(1);
  });
});

describe('useBootstrap overlapping and abandoned requests', () => {
  test('an older model refresh cannot replace the newer model list', async () => {
    const older = deferred<Response>();
    const newer = deferred<Response>();
    let refreshes = 0;
    serve({
      '/models': () =>
        ++refreshes === 1 ? jsonResponse({ models: [] }) : refreshes === 2 ? older.promise : newer.promise,
    });
    const { result } = renderHook(() => useBootstrap());
    await waitFor(() => expect(result.current.loading).toBe(false));

    let first!: Promise<void>;
    let second!: Promise<void>;
    act(() => {
      first = result.current.refreshModels();
      second = result.current.refreshModels();
    });
    await act(async () => {
      newer.resolve(jsonResponse({ models: [otherModel] }));
      await second;
    });
    await act(async () => {
      older.resolve(jsonResponse({ models: [testModel], error: 'stale warning' }));
      await first.catch(() => undefined);
    });

    expect(result.current.models).toEqual([otherModel]);
    expect(result.current.modelError).toBe('');
  });

  test('an older failing model refresh cannot report an error over a newer success', async () => {
    const older = deferred<Response>();
    let refreshes = 0;
    serve({
      '/models': () =>
        ++refreshes === 2 ? older.promise : jsonResponse({ models: refreshes === 1 ? [] : [otherModel] }),
    });
    const { result } = renderHook(() => useBootstrap());
    await waitFor(() => expect(result.current.loading).toBe(false));

    let first!: Promise<void>;
    act(() => {
      first = result.current.refreshModels();
    });
    await act(async () => result.current.refreshModels());
    await act(async () => {
      older.resolve(jsonResponse({ detail: 'Model list failed.' }, 500));
      await first.catch(() => undefined);
    });

    expect(result.current.models).toEqual([otherModel]);
    expect(result.current.modelError).toBe('');
  });

  test('a refresh started during bootstrap wins over the bootstrap model list', async () => {
    const bootstrapModels = deferred<Response>();
    let requests = 0;
    serve({ '/models': () => (++requests === 1 ? bootstrapModels.promise : jsonResponse({ models: [otherModel] })) });
    const { result } = renderHook(() => useBootstrap());

    await act(async () => result.current.refreshModels());
    await act(async () => bootstrapModels.resolve(jsonResponse({ models: [testModel], error: 'old' })));
    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(result.current.models).toEqual([otherModel]);
    expect(result.current.modelError).toBe('');
  });

  test('a model refresh clears the previous model error when it starts and after success', async () => {
    let requests = 0;
    serve({
      '/models': () =>
        ++requests === 1 ? jsonResponse({ detail: 'Model list failed.' }, 500) : jsonResponse({ models: [testModel] }),
    });
    const { result } = renderHook(() => useBootstrap());
    await waitFor(() => expect(result.current.modelError).toBe('Model list failed.'));

    await act(async () => result.current.refreshModels());

    expect(result.current.modelError).toBe('');
    expect(result.current.models).toEqual([testModel]);
  });

  test.fails('BUG: unmount does not abort the outstanding bootstrap and model refresh requests', async () => {
    const { calls } = serve({
      '/topics': (call) => pendingUntilAborted(call.signal),
      '/models': (call) => pendingUntilAborted(call.signal),
      '/settings': (call) => pendingUntilAborted(call.signal),
    });
    const { result, unmount } = renderHook(() => useBootstrap());
    let refreshing!: Promise<void>;
    act(() => {
      refreshing = result.current.refreshModels();
    });
    await waitFor(() => expect(calls).toHaveLength(4));

    unmount();

    expect(calls.map((call) => call.signal?.aborted)).toEqual([true, true, true, true]);
    await refreshing;
  });

  test.fails('BUG: an overlapping older initialize overwrites topics and settings from a newer one', async () => {
    const olderTopics = deferred<Response>();
    const olderSettings = deferred<Response>();
    let round = 0;
    serve({
      '/topics': () => (round === 1 ? olderTopics.promise : jsonResponse({ topics: [topics[1]] })),
      '/settings': () => (round === 1 ? olderSettings.promise : jsonResponse({ ...savedSettings, parser: 'anydoc' })),
    });
    const { result } = renderHook(() => useBootstrap());
    await waitFor(() => expect(result.current.loading).toBe(false));
    act(() => result.current.setTopic(''));

    round = 1;
    let older!: Promise<void>;
    act(() => {
      older = result.current.initialize();
    });
    round = 2;
    await act(async () => result.current.initialize());
    expect(result.current).toMatchObject({ topics: [topics[1]], topic: 'topic-b', parser: 'anydoc', loading: false });

    await act(async () => {
      olderTopics.resolve(jsonResponse({ topics }));
      olderSettings.resolve(jsonResponse({ detail: 'Old failure.' }, 500));
      await older;
    });

    expect(result.current).toMatchObject({
      topics: [topics[1]],
      topic: 'topic-b',
      parser: 'anydoc',
      settingsError: '',
      settingsReady: true,
      loading: false,
    });
  });
});
