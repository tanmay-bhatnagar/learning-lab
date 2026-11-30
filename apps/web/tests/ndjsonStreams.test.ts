import { describe, expect, test, vi } from 'vitest';
import { stream } from '../src/api/client';
import { streamDocumentSummary } from '../src/api/documentMap';
import { streamPrerequisites, type PrerequisiteAttempt } from '../src/api/prerequisites';
import { reprocessChat } from '../src/api/reprocess';
import { aborted } from '../src/lib/errors';
import captured from './fixtures/backendCapture.json';

type Event = Record<string, unknown>;
type Client = {
  name: string;
  events: Event[];
  incompleteError: RegExp;
  run: (signal: AbortSignal, onEvent: (event: unknown) => void) => Promise<unknown>;
};

const capture = captured as Record<string, { body: unknown }>;
const capturedEvents = (name: string) => structuredClone(capture[name].body) as Event[];
const MULTIBYTE = 'é – 数学 🙂 ∑';

function withMultibyteText(events: Event[]): Event[] {
  return events.map((event) => {
    if (event.type === 'token') return { ...event, text: `${MULTIBYTE} ${String(event.text)}` };
    if (event.type === 'done' && event.assessment) {
      const assessment = event.assessment as Event;
      return { ...event, assessment: { ...assessment, overview: `${MULTIBYTE} ${String(assessment.overview)}` } };
    }
    return event;
  });
}

const prerequisiteEvents = withMultibyteText(capturedEvents('prerequisites.stream.done'));
const prerequisiteStart = prerequisiteEvents[0] as {
  revision: string;
  section_id: string;
  attempt: PrerequisiteAttempt;
};
const versions = capture['messages.versions'].body as {
  messages: Array<{ id: string }>;
  active_path_id: string;
  session_revision: string;
};

const clients: Client[] = [
  {
    name: 'chat',
    events: withMultibyteText(capturedEvents('chat.stream.ordinary')),
    incompleteError: /Connection ended before the response completed/,
    run: (signal, onEvent) => stream('/chat', {}, signal, onEvent),
  },
  {
    name: 'reprocess',
    events: withMultibyteText(capturedEvents('reprocess.stream')),
    incompleteError: /Connection ended before the response completed/,
    run: (signal, onEvent) =>
      reprocessChat(
        '/reprocess',
        {
          request_id: crypto.randomUUID(),
          target_message_id: versions.messages[0].id,
          path_id: versions.active_path_id,
          session_revision: versions.session_revision,
          question: 'Again',
          file_ids: [],
          model: 'journey-model',
          context_limit: 32768,
          extra_search: false,
        },
        signal,
        onEvent,
      ),
  },
  {
    name: 'section summary',
    events: withMultibyteText(capturedEvents('summary.stream.done')),
    incompleteError: /Connection ended before the summary completed/,
    run: (signal, onEvent) => streamDocumentSummary('/summary', {}, signal, onEvent),
  },
  {
    name: 'prerequisites',
    events: prerequisiteEvents,
    incompleteError: /Connection ended before prerequisite generation completed/,
    run: (signal, onEvent) =>
      streamPrerequisites(
        prerequisiteStart.attempt.topic_id,
        prerequisiteStart.attempt.file_id,
        prerequisiteStart.section_id,
        { revision: prerequisiteStart.revision, model: 'journey-model', context_limit: 32768, think: null },
        signal,
        onEvent,
      ),
  },
];

function chunked(bytes: Uint8Array, size: number): Uint8Array[] {
  const chunks: Uint8Array[] = [];
  for (let start = 0; start < bytes.length; start += size) chunks.push(bytes.slice(start, start + size));
  return chunks;
}

function streamResponse(chunks: Uint8Array[], onCancel = () => {}): Response {
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(chunk);
        controller.close();
      },
      cancel: onCancel,
    }),
    { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } },
  );
}

const encode = (text: string) => new TextEncoder().encode(text);
const lines = (events: Event[]) => events.map((event) => JSON.stringify(event));

const framings: Array<[string, (events: Event[]) => Uint8Array[]]> = [
  ['one byte per chunk, splitting multi-byte characters', (events) => chunked(encode(lines(events).join('\n')), 1)],
  ['three bytes per chunk', (events) => chunked(encode(`${lines(events).join('\n')}\n`), 3)],
  ['CRLF line endings', (events) => [encode(`${lines(events).join('\r\n')}\r\n`)]],
  ['blank and whitespace-only lines', (events) => [encode(`\n${lines(events).join('\n  \n\n')}\n\n`)]],
  ['the whole stream in one chunk without a trailing newline', (events) => [encode(lines(events).join('\n'))]],
  ['each record in its own chunk', (events) => lines(events).map((line) => encode(`${line}\n`))],
];

describe.each(clients)('$name NDJSON framing', (client) => {
  test('the captured stream contains non-ASCII text that must survive decoding', () => {
    expect(JSON.stringify(client.events)).toContain(MULTIBYTE);
  });

  test.each(framings)('delivers every event unchanged with %s', async (_name, frame) => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => streamResponse(frame(client.events))),
    );
    const received: unknown[] = [];
    await client.run(new AbortController().signal, (event) => received.push(event));
    expect(received).toEqual(client.events);
  });

  test('a stream that ends without its terminal event is an error, after delivering earlier events', async () => {
    const partial = client.events.slice(0, -1);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => streamResponse([encode(`${lines(partial).join('\n')}\n`)])),
    );
    const received: unknown[] = [];
    await expect(client.run(new AbortController().signal, (event) => received.push(event))).rejects.toThrow(
      client.incompleteError,
    );
    expect(received).toEqual(partial);
  });

  test('a record that is not JSON fails visibly', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => streamResponse([encode(`${lines(client.events.slice(0, 1))[0]}\n{"type":\n`)])),
    );
    await expect(client.run(new AbortController().signal, () => {})).rejects.toThrow(/not JSON/);
  });

  test('stops reading and cancels the response body once the terminal event arrives', async () => {
    const onCancel = vi.fn();
    const trailing = encode('{"type":"token","text":"after terminal"}\n');
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        streamResponse([...lines(client.events).map((line) => encode(`${line}\n`)), trailing], onCancel),
      ),
    );
    const received: unknown[] = [];
    await client.run(new AbortController().signal, (event) => received.push(event));
    expect(received).toEqual(client.events);
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  test('ignores records that follow the terminal event in the same network chunk', async () => {
    const trailing = ['{"type":"token","text":"after terminal"}', '{"type":"error","message":"after terminal"}'];
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => streamResponse([encode(`${[...lines(client.events), ...trailing].join('\n')}\n`)])),
    );
    const received: unknown[] = [];
    await client.run(new AbortController().signal, (event) => received.push(event));
    expect(received).toEqual(client.events);
  });

  test('aborting mid-stream rejects with an AbortError after delivering earlier events', async () => {
    const controller = new AbortController();
    const first = encode(`${lines(client.events.slice(0, 1))[0]}\n`);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init: RequestInit) => {
        const signal = init.signal as AbortSignal;
        return new Response(
          new ReadableStream<Uint8Array>({
            start(source) {
              source.enqueue(first);
              signal.addEventListener('abort', () => source.error(new DOMException('Aborted', 'AbortError')));
            },
          }),
          { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } },
        );
      }),
    );
    const received: unknown[] = [];
    const run = client.run(controller.signal, (event) => {
      received.push(event);
      controller.abort();
    });
    const error = await run.then(
      () => null,
      (reason: unknown) => reason,
    );
    expect(aborted(error)).toBe(true);
    expect(received).toEqual(client.events.slice(0, 1));
  });

  test('passes the abort signal to fetch', async () => {
    const fetchMock = vi.fn(async () => streamResponse([encode(lines(client.events).join('\n'))]));
    vi.stubGlobal('fetch', fetchMock);
    const controller = new AbortController();
    await client.run(controller.signal, () => {});
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringMatching(/^\/api\//),
      expect.objectContaining({ method: 'POST', signal: controller.signal }),
    );
  });
});
