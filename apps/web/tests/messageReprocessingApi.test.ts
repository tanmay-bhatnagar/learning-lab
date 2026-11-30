import { afterEach, describe, expect, test, vi } from 'vitest';
import { messagesWithVersionsSchema } from '../src/api/messageReprocessing';
import { reprocessChat } from '../src/api/reprocess';

const operationId = '32a53572-c86a-4ebf-b1b0-b4dab107af1d';
const targetId = '840a27dc-944c-42b6-b6c4-bdb4c384e98a';
const alternateQuestionId = 'c3134bc6-b024-4268-a1b9-69a2b534c139';
const originalPathId = '53f21507-9689-44e1-8569-46e4a2642b7c';
const alternatePathId = '0f358019-6c85-478c-b283-954a3d7940f4';
const sessionRevision = 'a'.repeat(64);

const request = {
  request_id: operationId,
  target_message_id: targetId,
  path_id: originalPathId,
  session_revision: sessionRevision,
  question: 'Edited question',
  file_ids: ['paper-a'],
  model: 'local-model',
  think: false,
  context_limit: 32768,
  extra_search: false,
};

afterEach(() => vi.unstubAllGlobals());

describe('message reprocessing API contract', () => {
  test('validates stable message/path/version metadata without guessing IDs', () => {
    const history = messagesWithVersionsSchema.parse({
      messages: [
        { id: targetId, role: 'user', content: 'Question', file_ids: ['paper-a'] },
        { id: operationId, role: 'assistant', content: 'Answer' },
      ],
      context: { used: 100, limit: 32768 },
      session_revision: sessionRevision,
      active_path_id: originalPathId,
      paths: [
        { id: originalPathId, message_ids: [targetId, operationId] },
        {
          id: alternatePathId,
          message_ids: [alternateQuestionId],
          origin: { path_id: originalPathId, question_message_id: targetId },
        },
      ],
      versions: [
        {
          question_message_id: targetId,
          alternatives: [
            { message_id: targetId, path_id: originalPathId, status: 'saved', selected: true },
            { message_id: alternateQuestionId, path_id: alternatePathId, status: 'running', selected: false },
          ],
        },
      ],
    });

    expect(history.messages[0].id).toBe(targetId);
    expect(history.messages[0].file_ids).toEqual(['paper-a']);
    expect(history.active_path_id).toBe(originalPathId);
    expect(history.versions?.[0]?.alternatives[1]).toMatchObject({
      message_id: alternateQuestionId,
      path_id: alternatePathId,
      status: 'running',
      selected: false,
    });
    expect(() =>
      messagesWithVersionsSchema.parse({
        messages: [],
        session_revision: sessionRevision,
        active_path_id: 'not-a-uuid',
        paths: [],
        versions: [],
      }),
    ).toThrow();
  });

  test('accepts older message history without inventing version IDs', () => {
    const history = messagesWithVersionsSchema.parse({
      messages: [{ role: 'user', content: 'Legacy question' }],
    });

    expect(history.session_revision).toBeUndefined();
    expect(history.active_path_id).toBeUndefined();
    expect(history.messages[0].id).toBeUndefined();
  });

  test('returns an already-accepted operation without treating its JSON body as a stream', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ already_accepted: true, operation_id: operationId, status: 'running' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const onEvent = vi.fn();
    const controller = new AbortController();

    const result = await reprocessChat('/topics/topic-a/reprocess', request, controller.signal, onEvent);

    expect(result).toEqual({ already_accepted: true, operation_id: operationId, status: 'running' });
    expect(onEvent).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/topics/topic-a/reprocess',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify(request),
        signal: controller.signal,
      }),
    );
  });

  test('refuses a malformed request before sending it', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    for (const invalid of [
      { ...request, target_message_id: 'not-a-uuid' },
      { ...request, session_revision: 'short' },
      { ...request, unexpected: true },
    ]) {
      await expect(
        reprocessChat('/topics/topic-a/reprocess', invalid as typeof request, new AbortController().signal, vi.fn()),
      ).rejects.toThrow(/^Invalid reprocess request/);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  test('an already-accepted JSON body must be a valid operation acknowledgement', async () => {
    for (const body of [
      { already_accepted: true, operation_id: operationId, status: 'unknown' },
      { already_accepted: false, operation_id: operationId, status: 'running' },
      { already_accepted: true, operation_id: 'not-a-uuid', status: 'running' },
    ]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(body)));
      const onAccepted = vi.fn();
      await expect(
        reprocessChat('/topics/topic-a/reprocess', request, new AbortController().signal, vi.fn(), onAccepted),
      ).rejects.toThrow(/^Invalid reprocess response/);
      expect(onAccepted).not.toHaveBeenCalled();
    }
  });

  test('forwards normal NDJSON reprocessing events through the same typed stream contract', async () => {
    const events = [
      { type: 'thinking', text: 'Planning' },
      { type: 'token', text: 'New answer' },
      { type: 'done', model: 'local-model', context: { used: 90, limit: 32768 } },
    ];
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(events.map((event) => JSON.stringify(event)).join('\n'), {
          status: 200,
          headers: { 'Content-Type': 'application/x-ndjson' },
        }),
      ),
    );
    const received: unknown[] = [];

    const result = await reprocessChat('/topics/topic-a/reprocess', request, new AbortController().signal, (event) => {
      received.push(event);
    });

    expect(result).toEqual({ already_accepted: false });
    expect(received).toEqual(events);
  });
});
