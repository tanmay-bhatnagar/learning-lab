import { act, renderHook, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, test, vi } from 'vitest';
import type { Model, Settings } from '../src/api/types';
import { useSettings } from '../src/hooks/useSettings';
import {
  activityLedger,
  deferred,
  jsonResponse,
  stubFetch,
  testModel,
  testSettings,
  useLedgerActivity,
  type FetchCall,
} from './hookHarness';

const otherModel: Model = { ...testModel, id: 'model-b', name: 'Model B', display_name: 'Model B' };

function serveSettings(respond: (call: FetchCall) => Promise<Response> | Response = (call) => jsonResponse(call.body)) {
  return stubFetch((call) =>
    call.path === '/settings' && call.method === 'PUT' ? respond(call) : jsonResponse({ detail: 'Not found' }, 404),
  );
}

function renderSettings(ready = true) {
  const ledger = activityLedger();
  const setContext = vi.fn();
  const setError = vi.fn();
  const setParser = vi.fn();
  const view = renderHook(
    (props: { ready: boolean }) => {
      const activity = useLedgerActivity(ledger);
      const [settings, setSettings] = useState<Settings>(testSettings);
      const ui = useSettings(
        settings,
        setSettings,
        setParser,
        [testModel, otherModel],
        setContext,
        setError,
        activity.activity,
        activity,
        props.ready,
      );
      return { ui, settings, setSettings, activity };
    },
    { initialProps: { ready } },
  );
  return { ...view, ledger, setContext, setError, setParser };
}

describe('useSettings saving', () => {
  test('saves the draft, adopts the server value and keeps the context meter when model and limit are unchanged', async () => {
    const { calls } = serveSettings((call) => jsonResponse({ ...(call.body as Settings), parser: 'markitdown' }));
    const view = renderSettings();
    act(() => view.result.current.ui.setDraft({ ...testSettings, retrieval_top_k: 9 }));

    await act(async () => view.result.current.ui.saveDraft());

    expect(calls).toHaveLength(1);
    expect(calls[0].body).toEqual({ ...testSettings, retrieval_top_k: 9 });
    expect(view.result.current.settings).toEqual({ ...testSettings, retrieval_top_k: 9, parser: 'markitdown' });
    expect(view.result.current.ui.draft).toEqual(view.result.current.settings);
    expect(view.setParser).toHaveBeenLastCalledWith('markitdown');
    expect(view.setContext).not.toHaveBeenCalled();
    expect(view.result.current.ui.notice).toBe('Settings saved. They will apply to your next message.');
    expect(view.ledger).toEqual({ begun: ['saveSettings'], ends: 1 });
  });

  test('resets the context meter exactly once when the saved context limit changes', async () => {
    serveSettings();
    const view = renderSettings();
    act(() => view.result.current.ui.setDraft({ ...testSettings, context_limit: 8192 }));

    await act(async () => view.result.current.ui.saveDraft());

    expect(view.setContext.mock.calls).toEqual([[{}]]);
  });

  test.each([
    ['below the minimum', 512],
    ['above the maximum', 65536],
    ['fractional', 2048.5],
  ])('rejects a context limit %s before any request or activity', async (_case, contextLimit) => {
    const { mock } = serveSettings();
    const view = renderSettings();
    act(() => view.result.current.ui.setDraft({ ...testSettings, context_limit: contextLimit }));

    await act(async () => view.result.current.ui.saveDraft());

    expect(mock).not.toHaveBeenCalled();
    expect(view.setError).toHaveBeenLastCalledWith('Context size must be a whole number between 1,024 and 32,768.');
    expect(view.ledger).toEqual({ begun: [], ends: 0 });
  });

  test('a failed save reports the server detail, keeps the saved settings and releases the activity', async () => {
    serveSettings(() => jsonResponse({ detail: 'Settings file is read-only.' }, 500));
    const view = renderSettings();
    act(() => view.result.current.ui.setDraft({ ...testSettings, retrieval_top_k: 2 }));

    await act(async () => view.result.current.ui.saveDraft());

    expect(view.setError).toHaveBeenLastCalledWith('Settings file is read-only.');
    expect(view.result.current.settings).toEqual(testSettings);
    expect(view.result.current.ui.notice).toBe('');
    expect(view.ledger).toEqual({ begun: ['saveSettings'], ends: 1 });
    expect(view.result.current.activity.activity).toBe('idle');
  });

  test('a save that the server answers with a different model is an error, not a success notice', async () => {
    serveSettings(() => jsonResponse(testSettings));
    const view = renderSettings();
    act(() => view.result.current.ui.setDraft({ ...testSettings, model: 'model-b' }));

    await act(async () => view.result.current.ui.saveDraft());

    expect(view.setError).toHaveBeenLastCalledWith(
      'The server did not apply the selected model. Please select it again.',
    );
    expect(view.result.current.ui.notice).toBe('');
    expect(view.result.current.settings).toEqual(testSettings);
  });

  test('a new save clears the previous notice before its request completes', async () => {
    const second = deferred<Response>();
    let puts = 0;
    serveSettings((call) => (++puts === 1 ? jsonResponse(call.body) : second.promise));
    const view = renderSettings();
    await act(async () => view.result.current.ui.saveDraft());
    expect(view.result.current.ui.notice).not.toBe('');

    let saving!: Promise<void>;
    act(() => {
      saving = view.result.current.ui.saveDraft();
    });
    expect(view.result.current.ui.notice).toBe('');
    await act(async () => {
      second.resolve(jsonResponse(testSettings));
      await saving;
    });
  });

  test('replacing the settings from outside resets an unsaved draft', () => {
    const view = renderSettings();
    act(() => view.result.current.ui.setDraft({ ...testSettings, retrieval_top_k: 1 }));

    act(() => view.result.current.setSettings({ ...testSettings, embedding_model: 'embedding-b' }));

    expect(view.result.current.ui.draft).toEqual({ ...testSettings, embedding_model: 'embedding-b' });
  });
});

describe('useSettings model selection', () => {
  test('selects a model at the full app context limit, reports it and resets the context meter', async () => {
    const response = deferred<Response>();
    const { calls } = serveSettings(() => response.promise);
    const view = renderSettings();

    act(() => view.result.current.ui.selectModel('model-b'));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(view.result.current.ui.switching).toBe('model-b');
    expect(calls[0].body).toEqual({ ...testSettings, model: 'model-b', context_limit: 32768 });

    await act(async () => response.resolve(jsonResponse(calls[0].body)));

    await waitFor(() => expect(view.result.current.ui.switching).toBe(''));
    expect(view.result.current.settings.model).toBe('model-b');
    expect(view.result.current.ui.selectionStatus).toBe('Model B selected. Your next message will use it.');
    expect(view.result.current.ui.selectionError).toBe('');
    expect(view.setContext.mock.calls).toEqual([[{}]]);
    expect(view.ledger).toEqual({ begun: ['selectModel'], ends: 1 });
  });

  test('reports a server that did not apply the selected model and keeps the meter of the unchanged model', async () => {
    serveSettings(() => jsonResponse(testSettings));
    const view = renderSettings();

    await act(async () => view.result.current.ui.selectModel('model-b'));
    await waitFor(() => expect(view.ledger.ends).toBe(1));

    expect(view.result.current.ui.selectionError).toBe(
      'The server did not apply the selected model. Please select it again.',
    );
    expect(view.result.current.ui.selectionStatus).toBe('');
    expect(view.result.current.ui.switching).toBe('');
    expect(view.result.current.settings.model).toBe('model-a');
    expect(view.setContext).not.toHaveBeenCalled();
  });

  test('a failed selection is shown on the selector, not as the page error', async () => {
    serveSettings(() => jsonResponse({ detail: 'Model is not installed.' }, 400));
    const view = renderSettings();

    await act(async () => view.result.current.ui.selectModel('model-b'));
    await waitFor(() => expect(view.ledger.ends).toBe(1));

    expect(view.result.current.ui.selectionError).toBe('Model is not installed.');
    expect(view.setError.mock.calls).toEqual([['']]);
    expect(view.result.current.ui.switching).toBe('');
  });

  test.each([
    ['the current model', 'model-a'],
    ['an unknown model', 'model-missing'],
  ])('selecting %s does nothing', async (_case, id) => {
    const { mock } = serveSettings();
    const view = renderSettings();

    await act(async () => view.result.current.ui.selectModel(id));

    expect(mock).not.toHaveBeenCalled();
    expect(view.ledger.begun).toEqual([]);
  });

  test('a busy shared activity blocks both saving and model selection', async () => {
    const { mock } = serveSettings();
    const view = renderSettings();
    act(() => {
      view.result.current.activity.begin('upload');
    });

    await act(async () => {
      await view.result.current.ui.saveDraft();
      view.result.current.ui.selectModel('model-b');
    });

    expect(mock).not.toHaveBeenCalled();
    expect(view.ledger).toEqual({ begun: ['upload'], ends: 0 });
  });

  test('settings that have not loaded cannot be written', async () => {
    const { mock } = serveSettings();
    const view = renderSettings(false);

    await act(async () => {
      await view.result.current.ui.saveDraft();
      view.result.current.ui.selectModel('model-b');
    });

    expect(mock).not.toHaveBeenCalled();
  });
});
