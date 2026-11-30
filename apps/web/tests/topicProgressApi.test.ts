import { afterEach, describe, expect, test, vi } from 'vitest';
import { draftTopicProgress, getTopicProgress, saveTopicProgress, topicProgressSchema } from '../src/api/topicProgress';

const emptyProgress = { version: 1, revision: 0, updated_at: null, progress: '' };
const savedProgress = {
  version: 1,
  revision: 4,
  updated_at: '2026-10-20T12:30:00Z',
  progress: 'We compared two approaches.\nStill unclear: the second proof step.',
};

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

afterEach(() => vi.unstubAllGlobals());

describe('topic progress API', () => {
  test('validates the empty and saved authoritative records, including required nullable timestamp', () => {
    expect(topicProgressSchema.parse(emptyProgress)).toEqual(emptyProgress);
    expect(topicProgressSchema.parse(savedProgress)).toEqual(savedProgress);
    expect(topicProgressSchema.safeParse({ ...emptyProgress, updated_at: undefined }).success).toBe(false);
    expect(topicProgressSchema.safeParse({ ...emptyProgress, unrecognized: true }).success).toBe(false);
  });

  test('rejects a progress body over the storage byte limit before making a request', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      saveTopicProgress('topic-a', {
        expected_revision: 0,
        progress: 'é'.repeat(8_193),
      }),
    ).rejects.toThrow(/UTF-8 bytes/i);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('GET encodes the topic path and returns the server record', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(emptyProgress));
    vi.stubGlobal('fetch', fetchMock);

    await expect(getTopicProgress('topic/one')).resolves.toEqual(emptyProgress);
    expect(fetchMock).toHaveBeenCalledWith('/api/topics/topic%2Fone/progress', {});
  });

  test('PUT sends only the expected revision and Markdown body and accepts unchanged revision', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(savedProgress));
    vi.stubGlobal('fetch', fetchMock);
    const controller = new AbortController();

    await expect(
      saveTopicProgress('topic-a', { expected_revision: 4, progress: savedProgress.progress }, controller.signal),
    ).resolves.toEqual(savedProgress);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/topics/topic-a/progress',
      expect.objectContaining({
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
      }),
    );
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toEqual({
      expected_revision: 4,
      progress: savedProgress.progress,
    });
  });

  test('draft POST sends the disclosed zero-based history range and validates its candidate response', async () => {
    const draft = {
      revision: 4,
      progress: 'We compared two approaches.\nThe user asked about the proof step.',
      start_index: 2,
      end_index: 7,
    };
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(draft));
    vi.stubGlobal('fetch', fetchMock);
    const controller = new AbortController();

    await expect(
      draftTopicProgress(
        'topic-a',
        {
          conversation_id: 'default',
          expected_revision: 4,
          start_index: 2,
          end_index: 7,
          model: 'local-model',
          context_limit: 8192,
          think: false,
        },
        controller.signal,
      ),
    ).resolves.toEqual(draft);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/topics/topic-a/progress/draft',
      expect.objectContaining({
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
      }),
    );
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toEqual({
      conversation_id: 'default',
      expected_revision: 4,
      start_index: 2,
      end_index: 7,
      model: 'local-model',
      context_limit: 8192,
      think: false,
    });
  });

  test('draft POST binds the exact selected path, revision, and contiguous message IDs', async () => {
    const selection = {
      path_id: '11111111-1111-4111-8111-111111111111',
      session_revision: 'a'.repeat(64),
      message_ids: ['22222222-2222-4222-8222-222222222222', '33333333-3333-4333-8333-333333333333'],
    };
    const draft = {
      revision: 4,
      progress: 'A note tied to this answer version.',
      start_index: 2,
      end_index: 4,
      ...selection,
    };
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(draft));
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      draftTopicProgress('topic-a', {
        conversation_id: 'default',
        expected_revision: 4,
        start_index: 2,
        end_index: 4,
        model: 'local-model',
        context_limit: 8192,
        think: false,
        ...selection,
      }),
    ).resolves.toMatchObject(selection);

    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toMatchObject(selection);
  });

  test('rejects incomplete path selection and mismatched echoed selection', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        revision: 4,
        progress: 'Wrong branch.',
        start_index: 2,
        end_index: 4,
        path_id: '11111111-1111-4111-8111-111111111111',
        session_revision: 'a'.repeat(64),
        message_ids: ['33333333-3333-4333-8333-333333333333'],
      }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const base = {
      conversation_id: 'default',
      expected_revision: 4,
      start_index: 2,
      end_index: 4,
      model: 'local-model',
      context_limit: 8192,
      think: false as const,
    };

    await expect(
      draftTopicProgress('topic-a', { ...base, path_id: '11111111-1111-4111-8111-111111111111' }),
    ).rejects.toThrow();
    expect(fetchMock).not.toHaveBeenCalled();

    await expect(
      draftTopicProgress('topic-a', {
        ...base,
        path_id: '11111111-1111-4111-8111-111111111111',
        session_revision: 'a'.repeat(64),
        message_ids: ['22222222-2222-4222-8222-222222222222'],
      }),
    ).rejects.toThrow(/selected history range/i);
  });

  test('refuses a draft for another revision or with a path selection that was not requested', async () => {
    const base = {
      conversation_id: 'default',
      expected_revision: 4,
      start_index: 2,
      end_index: 4,
      model: 'local-model',
      context_limit: 8192,
      think: null,
    };
    const selection = {
      path_id: '11111111-1111-4111-8111-111111111111',
      session_revision: 'a'.repeat(64),
      message_ids: ['22222222-2222-4222-8222-222222222222', '33333333-3333-4333-8333-333333333333'],
    };
    const draft = { revision: 4, progress: 'Candidate', start_index: 2, end_index: 4 };
    const cases: [object, object][] = [
      [base, { ...draft, revision: 5 }],
      [base, { ...draft, ...selection }],
      [{ ...base, ...selection }, draft],
    ];
    for (const [input, response] of cases) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(response)));
      await expect(draftTopicProgress('topic-a', input as typeof base)).rejects.toThrow(
        /does not match its selected history range and saved revision/,
      );
    }
  });

  test('rejects an empty range before sending and refuses a draft for another range or revision', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(jsonResponse({ revision: 3, progress: 'Candidate', start_index: 1, end_index: 6 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      draftTopicProgress('topic-a', {
        conversation_id: 'default',
        expected_revision: 4,
        start_index: 2,
        end_index: 2,
        model: 'local-model',
        context_limit: 8192,
        think: null,
      }),
    ).rejects.toThrow(/range must not be empty/i);
    expect(fetchMock).not.toHaveBeenCalled();

    await expect(
      draftTopicProgress('topic-a', {
        conversation_id: 'default',
        expected_revision: 4,
        start_index: 2,
        end_index: 7,
        model: 'local-model',
        context_limit: 8192,
        think: null,
      }),
    ).rejects.toThrow(/does not match its selected history range/i);
  });
});
