import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, test, vi } from 'vitest';
import { useAppState } from '../src/hooks/useAppState';
import { createFakeApi, pdfFile, type FakeApiOptions } from './fakeApi';
import { submitEvent } from './hookHarness';

type Seen = { method: string; path: string; signal?: AbortSignal };

function installRecordingApi(options?: FakeApiOptions) {
  const fake = createFakeApi(options);
  const seen: Seen[] = [];
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    seen.push({
      method: (init?.method ?? 'GET').toUpperCase(),
      path: new URL(url, 'http://test.local').pathname.replace(/^\/api/, ''),
      signal: init?.signal ?? undefined,
    });
    return fake.fetch(input, init);
  });
  return { fake, seen };
}

async function renderReadyApp() {
  const view = renderHook(() => useAppState());
  await waitFor(() => expect(view.result.current.session.topicReady).toBe(true));
  await waitFor(() => expect(view.result.current.bootstrap.settingsReady).toBe(true));
  return view;
}

const chatPath = /\/topics\/topic-a\/conversations\/default\/chat$/;

describe('useAppState lifecycle', () => {
  test('unmount aborts an in-flight chat stream and releases the shared activity', async () => {
    const { fake, seen } = installRecordingApi();
    const held = fake.pauseNext({ method: 'POST', path: chatPath });
    const { result, unmount } = await renderReadyApp();
    act(() => result.current.session.setInput('What is the method?'));

    act(() => {
      void result.current.send(submitEvent());
    });
    await act(async () => held.reached);
    expect(result.current.activity).toBe('sending');

    unmount();

    expect(seen.find((call) => chatPath.test(call.path))?.signal?.aborted).toBe(true);
  });

  test('unmount aborts an in-flight upload batch', async () => {
    const { fake, seen } = installRecordingApi();
    const held = fake.pauseNext({ method: 'POST', path: '/topics/topic-a/files' });
    const { result, unmount } = await renderReadyApp();

    act(() => result.current.upload([pdfFile('notes.pdf')]));
    await act(async () => held.reached);
    expect(result.current.activity).toBe('uploading');

    unmount();

    expect(seen.find((call) => call.method === 'POST' && call.path === '/topics/topic-a/files')?.signal?.aborted).toBe(
      true,
    );
  });

  test('selecting another topic stops the in-flight chat before switching', async () => {
    const { fake, seen } = installRecordingApi();
    const held = fake.pauseNext({ method: 'POST', path: chatPath });
    const { result } = await renderReadyApp();
    act(() => result.current.session.setInput('A question about topic A'));
    act(() => {
      void result.current.send(submitEvent());
    });
    await act(async () => held.reached);

    await act(async () => result.current.selectTopic('topic-b'));

    expect(seen.find((call) => chatPath.test(call.path))?.signal?.aborted).toBe(true);
    expect(result.current.bootstrap.topic).toBe('topic-b');
    await waitFor(() => expect(result.current.session.topicReady).toBe(true));
    expect(result.current.activity).toBe('idle');
  });
});

describe('useAppState topics', () => {
  test('creating a topic adds and selects it, closes the form and returns to the workspace', async () => {
    const { fake } = installRecordingApi();
    const { result } = await renderReadyApp();
    act(() => {
      result.current.setPage('settings');
      result.current.setNewTopic('  Linear algebra  ');
    });

    await act(async () => result.current.createTopic(submitEvent()));

    expect(fake.topicPostCount).toBe(1);
    expect(fake.requestsTo({ method: 'POST', path: '/topics' })[0]?.body).toEqual({ name: 'Linear algebra' });
    expect(result.current.bootstrap.topics.map((topic) => topic.name)).toContain('Linear algebra');
    expect(result.current.bootstrap.topic).toBe('topic-3');
    expect(result.current).toMatchObject({ newTopic: null, page: 'workspace', creating: false });
  });

  test('a failed topic creation keeps the form open with the server detail', async () => {
    const { fake } = installRecordingApi();
    fake.failNext({ method: 'POST', path: '/topics' }, 409, 'A topic with this name already exists.');
    const { result } = await renderReadyApp();
    act(() => result.current.setNewTopic('Topic A'));

    await act(async () => result.current.createTopic(submitEvent()));

    expect(result.current.bootstrap.error).toBe('A topic with this name already exists.');
    expect(result.current).toMatchObject({ newTopic: 'Topic A', creating: false });
    expect(result.current.bootstrap.topic).toBe('topic-a');
    expect(result.current.bootstrap.topics).toHaveLength(2);
  });

  test('a blank topic name sends nothing', async () => {
    const { fake } = installRecordingApi();
    const { result } = await renderReadyApp();
    act(() => result.current.setNewTopic('   '));

    await act(async () => result.current.createTopic(submitEvent()));

    expect(fake.topicPostCount).toBe(0);
  });
});

describe('useAppState profile activity', () => {
  test('a busy workspace refuses a profile action without running it', async () => {
    const { fake } = installRecordingApi();
    const held = fake.pauseNext({ method: 'POST', path: '/topics/topic-a/files' });
    const { result } = await renderReadyApp();
    act(() => result.current.upload([pdfFile('notes.pdf')]));
    await act(async () => held.reached);
    const action = vi.fn(async () => {});

    await act(async () => {
      await expect(result.current.runProfileActivity('saveProficiency', action)).rejects.toThrow(
        'Finish the current action before changing My proficiency.',
      );
    });

    expect(action).not.toHaveBeenCalled();
    expect(result.current.activity).toBe('uploading');
    held.release();
    await waitFor(() => expect(result.current.activity).toBe('idle'));
  });

  test('a profile action holds the activity against a nested one, and a failure rethrows and releases it', async () => {
    installRecordingApi();
    const { result } = await renderReadyApp();
    const nested = vi.fn(async () => {});

    await act(async () => {
      await expect(
        result.current.runProfileActivity('manageCv', async () => {
          await expect(result.current.runProfileActivity('refreshProficiency', nested)).rejects.toThrow(
            'Finish the current action before changing My proficiency.',
          );
          throw new Error('CV upload failed.');
        }),
      ).rejects.toThrow('CV upload failed.');
    });

    expect(nested).not.toHaveBeenCalled();
    expect(result.current.activity).toBe('idle');
  });
});
