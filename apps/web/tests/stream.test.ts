import { expect, test, vi } from 'vitest';
import { stream } from '../src/api/client';
import type { StreamEvent } from '../src/api/types';

function response(chunks: string[]): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    }),
  );
}

async function collect(chunks: string[]): Promise<StreamEvent[]> {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => response(chunks)),
  );
  const events: StreamEvent[] = [];
  await stream('/chat', {}, new AbortController().signal, (event) => events.push(event));
  return events;
}

test('NDJSON handles split records, blank lines, thinking, and final record without newline', async () => {
  const events = await collect([
    '{"type":"thinking","te',
    'xt":"consider"}\n\n{"type":"token","text":"answer"}\n',
    '{"type":"done","context":{"used":123,"limit":8192}}',
  ]);
  expect(events).toEqual([
    { type: 'thinking', text: 'consider' },
    { type: 'token', text: 'answer' },
    { type: 'done', context: { used: 123, limit: 8192 } },
  ]);
});

test('premature EOF is an error and preserves delivered tokens', async () => {
  const events: StreamEvent[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => response(['{"type":"token","text":"partial"}\n'])),
  );
  await expect(stream('/chat', {}, new AbortController().signal, (event) => events.push(event))).rejects.toThrow(
    /before the response completed/,
  );
  expect(events).toEqual([{ type: 'token', text: 'partial' }]);
});

test('server stream errors surface the actual message', async () => {
  await expect(collect(['{"type":"error","message":"Model unavailable"}\n'])).rejects.toThrow('Model unavailable');
});

test('HTTP errors surface API detail', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify({ detail: 'Topic missing' }), { status: 404 })),
  );
  await expect(stream('/chat', {}, new AbortController().signal, () => {})).rejects.toThrow('Topic missing');
});

test('done event preserves actual model metadata for assistant attribution', async () => {
  const events = await collect([
    '{"type":"token","text":"answer"}\n{"type":"done","model":"qwen3.5:9b-q4_K_M","context":{"limit":32768}}',
  ]);
  expect(events.at(-1)).toEqual({ type: 'done', model: 'qwen3.5:9b-q4_K_M', context: { limit: 32768 } });
});
