import { describe, expect, test, vi } from 'vitest';
import { z } from 'zod';
import { api, json, parseErrorDetail, readErrorDetail, stream, streamResponse } from '../src/api/client';

const ndjson = (text: string, status = 200) =>
  new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(text));
        controller.close();
      },
    }),
    { status },
  );

describe('api client', () => {
  test('turns FastAPI validation arrays into readable messages without exposing debug fields', () => {
    expect(parseErrorDetail({ detail: 'Topic missing' }, 'fallback')).toBe('Topic missing');
    expect(
      parseErrorDetail(
        {
          detail: [
            {
              type: 'missing',
              loc: ['body', 'name'],
              msg: 'Field required',
              input: {},
            },
          ],
        },
        'fallback',
      ),
    ).toBe('Name is required.');
    const invalidTopic = 'Bad\u007fTopic';
    const validationMessage = 'Topic name must contain printable text.';
    const message = parseErrorDetail(
      {
        detail: [
          {
            type: 'value_error',
            loc: ['body', 'name'],
            msg: `Value error, ${validationMessage}`,
            input: invalidTopic,
            ctx: { error: {} },
          },
        ],
      },
      'fallback',
    );
    expect(message).toBe(validationMessage);
    expect(message).not.toContain(invalidTopic);
    expect(message).not.toContain('input');
    expect(message).not.toContain('ctx');
    expect(parseErrorDetail({ detail: [{ unknown: 'debug data' }] }, 'fallback')).toBe('fallback');
    expect(parseErrorDetail({ detail: { error: 'legacy structured error' } }, 'fallback')).toBe(
      JSON.stringify({ error: 'legacy structured error' }),
    );
    expect(parseErrorDetail({}, 'fallback')).toBe('fallback');
    expect(parseErrorDetail(null, 'fallback')).toBe('fallback');
    expect(parseErrorDetail('plain text', 'fallback')).toBe('fallback');
  });

  test.each([
    [[], 'fallback'],
    [[{ type: 'value_error', loc: [{}], msg: 'Untrusted issue' }], 'fallback'],
    [[{ type: 'value_error', loc: ['body', 'name'], msg: 'Bad name.' }, { unknown: true }], 'fallback'],
    [[{ type: 'value_error', loc: ['body', 'name'], msg: '   ' }], 'fallback'],
    [[{ type: 'value_error', loc: ['body', 'name'], msg: '' }], 'fallback'],
    [
      [
        { type: 'value_error', loc: ['body', 'name'], msg: 'Value error, Bad name.' },
        { type: 'value_error', loc: ['body', 'name'], msg: 'Bad name.' },
      ],
      'Bad name.',
    ],
    [
      [
        { type: 'value_error', loc: ['body', 'name'], msg: 'Bad name.' },
        { type: 'value_error', loc: ['body', 'model'], msg: 'Choose a model.' },
      ],
      'Bad name. Choose a model.',
    ],
  ])('handles validation issue coverage without dumping unknown fields (%#)', (detail, expected) => {
    expect(parseErrorDetail({ detail }, 'fallback')).toBe(expected);
  });

  test('readErrorDetail falls back to the status message when the error body is not JSON', async () => {
    await expect(
      readErrorDetail(new Response('<html>Bad gateway</html>', { status: 502 }), 'Request failed (502)'),
    ).resolves.toBe('Request failed (502)');
  });

  test('api sends the request under /api and returns the parsed payload', async () => {
    const fetchMock = vi.fn(async () => Response.json({ name: 'Topic' }));
    vi.stubGlobal('fetch', fetchMock);
    const init = json({ name: 'Topic' });
    await expect(api('/topics', z.object({ name: z.string() }), init)).resolves.toEqual({ name: 'Topic' });
    expect(fetchMock).toHaveBeenCalledWith('/api/topics', init);
    expect(init).toEqual({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{"name":"Topic"}',
    });
  });

  test('api reports the HTTP status when an error response has no detail', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('', { status: 503 })),
    );
    await expect(api('/topics', z.unknown())).rejects.toThrow('Request failed (503)');
  });

  test('api reports the API detail of an error response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json({ detail: 'Topic progress changed.' }, { status: 409 })),
    );
    await expect(api('/topics/t/progress', z.unknown())).rejects.toThrow('Topic progress changed.');
  });
});

describe('chat stream boundary', () => {
  test('onAccepted runs once, after HTTP success and before the first event', async () => {
    const calls: string[] = [];
    await streamResponse(
      ndjson('{"type":"token","text":"a"}\n{"type":"done"}\n'),
      (event) => calls.push(event.type),
      () => calls.push('accepted'),
    );
    expect(calls).toEqual(['accepted', 'token', 'done']);
  });

  test('an HTTP rejection never reports acceptance and surfaces the detail', async () => {
    const onAccepted = vi.fn();
    await expect(
      streamResponse(Response.json({ detail: 'Prompt does not fit.' }, { status: 422 }), () => {}, onAccepted),
    ).rejects.toThrow('Prompt does not fit.');
    expect(onAccepted).not.toHaveBeenCalled();
  });

  test('an HTTP rejection without a JSON detail reports its status', async () => {
    await expect(streamResponse(new Response('oops', { status: 500 }), () => {})).rejects.toThrow('Chat failed (500)');
  });

  test('a successful response without a body is an error after acceptance', async () => {
    const onAccepted = vi.fn();
    await expect(streamResponse(new Response(null, { status: 200 }), () => {}, onAccepted)).rejects.toThrow(
      'The server returned no response stream.',
    );
    expect(onAccepted).toHaveBeenCalledTimes(1);
  });

  test('an empty successful stream is incomplete', async () => {
    await expect(streamResponse(ndjson(''), () => {})).rejects.toThrow(
      'Connection ended before the response completed.',
    );
  });

  test('an error event without a message uses a readable default', async () => {
    await expect(streamResponse(ndjson('{"type":"error","message":null}\n'), () => {})).rejects.toThrow(
      'The model could not complete this response.',
    );
  });

  test('an event with an undocumented evidence stage fails visibly', async () => {
    await expect(streamResponse(ndjson('{"type":"evidence_status","stage":"planning"}\n'), () => {})).rejects.toThrow(
      /Invalid stream event/,
    );
  });

  test('stream posts the JSON body with the caller signal', async () => {
    const fetchMock = vi.fn(async () => ndjson('{"type":"done"}\n'));
    vi.stubGlobal('fetch', fetchMock);
    const controller = new AbortController();
    await stream('/topics/t/conversations/c/chat', { message: 'hi' }, controller.signal, () => {});
    expect(fetchMock).toHaveBeenCalledWith('/api/topics/t/conversations/c/chat', {
      ...json({ message: 'hi' }),
      signal: controller.signal,
    });
  });
});
