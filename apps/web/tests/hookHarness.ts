import { useCallback, useMemo } from 'react';
import type { FormEvent } from 'react';
import { vi } from 'vitest';
import type { LabFile, Model, Settings, StreamEvent } from '../src/api/types';
import { useActivity } from '../src/hooks/useActivity';
import type { ActivityOp } from '../src/state/activity';

export type Deferred<T> = {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason: unknown) => void;
};

export function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((done, fail) => {
    resolve = done;
    reject = fail;
  });
  return { promise, resolve, reject };
}

export const abortError = () => new DOMException('Aborted', 'AbortError');

/** A request that never settles on its own and rejects with AbortError when its signal aborts, like fetch. */
export function pendingUntilAborted<T>(signal: AbortSignal | null | undefined): Promise<T> {
  return new Promise<T>((_resolve, reject) => {
    if (signal?.aborted) reject(abortError());
    signal?.addEventListener('abort', () => reject(abortError()), { once: true });
  });
}

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

export type FetchCall = {
  path: string;
  search: string;
  method: string;
  body: unknown;
  signal: AbortSignal | undefined;
};

/** Stubs global fetch with a handler that receives a decoded request; every call is recorded in order. */
export function stubFetch(handler: (call: FetchCall) => Promise<Response> | Response) {
  const calls: FetchCall[] = [];
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const parsed = new URL(url, 'http://test.local');
    const raw = init?.body;
    const call: FetchCall = {
      path: parsed.pathname.replace(/^\/api/, ''),
      search: parsed.search,
      method: (init?.method ?? 'GET').toUpperCase(),
      body: typeof raw === 'string' ? JSON.parse(raw) : raw,
      signal: init?.signal ?? undefined,
    };
    calls.push(call);
    return handler(call);
  });
  vi.stubGlobal('fetch', mock);
  return { calls, mock };
}

/** An NDJSON response whose events the test pushes explicitly; it is not tied to the request signal. */
export function ndjsonResponse() {
  const encoder = new TextEncoder();
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(value) {
      controller = value;
    },
  });
  return {
    response: new Response(body, { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } }),
    send(event: StreamEvent | Record<string, unknown>) {
      controller.enqueue(encoder.encode(`${JSON.stringify(event)}\n`));
    },
    close() {
      controller.close();
    },
    fail(reason: unknown) {
      controller.error(reason);
    },
  };
}

export const doneEvent = (model = 'model-a', limit = 4096): StreamEvent => ({
  type: 'done',
  model,
  context: { used: 21, limit },
  retrieval: { mode: 'none', warning: null, citations: [] },
});

export const submitEvent = () => ({ preventDefault: vi.fn() }) as unknown as FormEvent;

export const testSettings: Settings = {
  model: 'model-a',
  context_limit: 4096,
  parser: 'docling',
  embedding_model: 'embedding-a',
  retrieval_top_k: 6,
};

export const testModel: Model = {
  id: 'model-a',
  name: 'Model A',
  display_name: 'Model A',
  thinking: { type: 'toggle' },
};

export function labFile(id: string, overrides: Partial<LabFile> = {}): LabFile {
  return {
    id,
    name: `${id}.pdf`,
    status: 'ready',
    parser: 'docling',
    index_status: 'ready',
    index_mode: 'hybrid',
    page_count: 1,
    asset_count: 0,
    warnings: [],
    ...overrides,
  };
}

export type ActivityLedger = { begun: ActivityOp[]; ends: number };

export const activityLedger = (): ActivityLedger => ({ begun: [], ends: 0 });

/** The real activity owner, recording successful begins and every end so tests can assert balance. */
export function useLedgerActivity(ledger: ActivityLedger) {
  const { activity, begin, end } = useActivity();
  const trackedBegin = useCallback(
    (op: ActivityOp) => {
      const started = begin(op);
      if (started) ledger.begun.push(op);
      return started;
    },
    [begin, ledger],
  );
  const trackedEnd = useCallback(() => {
    ledger.ends += 1;
    end();
  }, [end, ledger]);
  return useMemo(() => ({ activity, begin: trackedBegin, end: trackedEnd }), [activity, trackedBegin, trackedEnd]);
}
