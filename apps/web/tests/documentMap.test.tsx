import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, test, vi } from 'vitest';
import mapFixture from './fixtures/documentMapApi.json';
import summaryContract from './fixtures/document-summary-import-contract.json';
import { mapSectionResponseSchema } from '../src/api/documentMap';
import { App } from '../src/App';
import type { LabFile } from '../src/api/types';
import { createFakeApi } from './fakeApi';

const mapFile: LabFile = {
  id: 'synthetic-paper',
  name: 'Synthetic paper.pdf',
  status: 'ready',
  parser: 'docling',
  page_count: 2,
  docling_name: 'synthetic-paper.docling.json',
};

const otherFiles: LabFile[] = [
  mapFile,
  {
    id: 'second-paper',
    name: 'Second synthetic paper.pdf',
    status: 'ready',
    parser: 'docling',
    docling_name: 'second-paper.docling.json',
  },
  { id: 'markdown-file', name: 'Markdown.pdf', status: 'ready', parser: 'markitdown' },
  { id: 'processing-file', name: 'Processing.pdf', status: 'processing', parser: 'docling' },
];
const versionedQuestionId = '22222222-2222-4222-8222-222222222222';
const versionedAnswerId = '33333333-3333-4333-8333-333333333333';
const versionedPathId = '11111111-1111-4111-8111-111111111111';
const alternateQuestionId = '44444444-4444-4444-8444-444444444444';
const alternateAnswerId = '55555555-5555-4555-8555-555555555555';
const alternatePathId = '66666666-6666-4666-8666-666666666666';
const versionedSessionRevision = 'a'.repeat(64);

function installMapApi(
  options: {
    stale?: boolean;
    invalid?: boolean;
    deferFirstGet?: boolean;
    deferBuild?: boolean;
    deferSummary?: boolean;
    deferImport?: boolean;
    changeRevisionAfterFirstGet?: boolean;
    versionedImport?: boolean;
  } = {},
) {
  const versionedBaseMessages = [
    { id: versionedQuestionId, role: 'user', content: 'Original question' },
    { id: versionedAnswerId, role: 'assistant', content: 'Original answer' },
  ];
  const base = createFakeApi({
    files: { 'topic-a': otherFiles },
    messages: options.versionedImport ? { 'topic-a': versionedBaseMessages } : undefined,
  });
  vi.stubGlobal('fetch', base.fetch);
  const mapCalls: { method: string; path: string }[] = [];
  const summaryCalls: { body: Record<string, unknown>; signal?: AbortSignal }[] = [];
  const importCalls: { path: string; body: Record<string, unknown> }[] = [];
  let built = false;
  let latestSummary: Record<string, unknown> | null = null;
  let latestAttempt: Record<string, unknown> | null = null;
  let firstGetStarted = false;
  let documentGetCount = 0;
  let releaseFirstGet: (() => void) | null = null;
  let releaseBuild: (() => void) | null = null;
  let releaseSummary: (() => void) | null = null;
  let releaseImport: (() => void) | null = null;
  let importedVersionedMessage: Record<string, unknown> | null = null;
  let canonicalHistoryGets = 0;
  const fakeFetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const parsed = new URL(url, 'http://test.local');
    if (
      options.versionedImport &&
      parsed.pathname === '/api/topics/topic-a/conversations/default/messages' &&
      parsed.searchParams.get('include_versions') === 'true'
    ) {
      canonicalHistoryGets += 1;
      const currentMessages = importedVersionedMessage
        ? [...versionedBaseMessages, importedVersionedMessage]
        : versionedBaseMessages;
      const currentPath = {
        id: versionedPathId,
        message_ids: currentMessages.map((message) => String(message.id)),
      };
      return new Response(
        JSON.stringify({
          messages: currentMessages,
          context: { used: 20, limit: 8192 },
          session_revision: importedVersionedMessage ? 'b'.repeat(64) : versionedSessionRevision,
          active_path_id: versionedPathId,
          paths: [
            currentPath,
            {
              id: alternatePathId,
              message_ids: [alternateQuestionId, alternateAnswerId],
              origin: { path_id: versionedPathId, question_message_id: versionedQuestionId },
            },
          ],
          versions: [
            {
              question_message_id: versionedQuestionId,
              alternatives: [
                { message_id: versionedQuestionId, path_id: versionedPathId, status: 'saved', selected: true },
                { message_id: alternateQuestionId, path_id: alternatePathId, status: 'completed', selected: false },
              ],
            },
          ],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    const summaryMatch = parsed.pathname.match(
      /^\/api\/topics\/([^/]+)\/files\/([^/]+)\/map\/sections\/([^/]+)\/summary$/,
    );
    if (summaryMatch) {
      const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
      summaryCalls.push({ body, signal: init?.signal as AbortSignal | undefined });
      const startEvent = summaryContract.summary_events[0];
      const doneEvent = summaryContract.summary_events[3];
      const attemptId = `summary-attempt-${summaryCalls.length}`;
      const summary = {
        ...summaryContract.summary,
        id: attemptId,
        revision: body.revision,
        section_id: decodeURIComponent(summaryMatch[3]),
      };
      const attempt = {
        ...startEvent.attempt,
        id: attemptId,
        revision: body.revision,
        section_id: decodeURIComponent(summaryMatch[3]),
      };
      const events = [
        {
          ...startEvent,
          attempt_id: attemptId,
          revision: body.revision,
          section_id: decodeURIComponent(summaryMatch[3]),
          attempt,
        },
        { ...summaryContract.summary_events[2], attempt_id: attemptId },
        {
          ...doneEvent,
          attempt_id: attemptId,
          summary,
          attempt: {
            ...attempt,
            status: 'completed',
            actual_model: 'fake-local-model',
            finished_at: summary.created_at,
            content: summary.content,
          },
        },
      ];
      latestSummary = summary;
      latestAttempt = events[2].attempt as Record<string, unknown>;
      if (options.deferSummary) {
        let finish: (() => void) | null = null;
        const done = new Promise<void>((resolve) => {
          finish = resolve;
        });
        releaseSummary = () => finish?.();
        (init?.signal as AbortSignal | undefined)?.addEventListener('abort', () => finish?.(), { once: true });
        const stream = new ReadableStream<Uint8Array>({
          async start(controller) {
            controller.enqueue(
              new TextEncoder().encode(`${JSON.stringify(events[0])}\n${JSON.stringify(events[1])}\n`),
            );
            await done;
            controller.enqueue(new TextEncoder().encode(`${JSON.stringify(events[2])}\n`));
            controller.close();
          },
        });
        return new Response(stream, { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } });
      }
      return new Response(`${events.map((event) => JSON.stringify(event)).join('\n')}\n`, {
        status: 200,
        headers: { 'Content-Type': 'application/x-ndjson' },
      });
    }
    const importMatch = parsed.pathname.match(/^\/api\/topics\/([^/]+)\/conversations\/([^/]+)\/summary-imports$/);
    if (importMatch) {
      const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
      importCalls.push({ path: parsed.pathname, body });
      const sourceMessage = summaryContract.import.message;
      const message = {
        ...sourceMessage,
        ...(options.versionedImport ? { id: '77777777-7777-4777-8777-777777777777' } : {}),
        summary_import: {
          ...sourceMessage.summary_import,
          file_id: body.file_id,
          revision: body.revision,
          section_id: body.section_id,
          summary_id: body.summary_id,
        },
      };
      if (options.versionedImport) importedVersionedMessage = message;
      const currentMessages = options.versionedImport ? [...versionedBaseMessages, message] : [message];
      const pathVersions = options.versionedImport
        ? {
            session_revision: 'b'.repeat(64),
            active_path_id: versionedPathId,
            paths: [
              { id: versionedPathId, message_ids: currentMessages.map((item) => String(item.id)) },
              {
                id: alternatePathId,
                message_ids: [alternateQuestionId, alternateAnswerId],
                origin: { path_id: versionedPathId, question_message_id: versionedQuestionId },
              },
            ],
            versions: [
              {
                question_message_id: versionedQuestionId,
                alternatives: [
                  { message_id: versionedQuestionId, path_id: versionedPathId, status: 'saved', selected: true },
                  { message_id: alternateQuestionId, path_id: alternatePathId, status: 'completed', selected: false },
                ],
              },
            ],
          }
        : {};
      const result = new Response(
        JSON.stringify({
          conversation_id: decodeURIComponent(importMatch[2]),
          imported: true,
          message,
          messages: currentMessages,
          context: { used: 25, limit: 8192 },
          ...pathVersions,
        }),
        { status: 200 },
      );
      if (options.deferImport) {
        return new Promise<Response>((resolve) => {
          releaseImport = () => resolve(result);
        });
      }
      return result;
    }
    const match = parsed.pathname.match(/^\/api\/topics\/([^/]+)\/files\/([^/]+)\/map(?:\/sections\/([^/]+))?$/);
    if (!match) return base.fetch(input, init);
    const method = (init?.method ?? 'GET').toUpperCase();
    mapCalls.push({ method, path: parsed.pathname });
    if (match[3]) {
      return new Response(JSON.stringify(mapFixture.section_response), { status: 200 });
    }
    documentGetCount += 1;
    if (method === 'POST') {
      built = true;
      if (options.deferBuild) {
        return new Promise<Response>((resolve) => {
          releaseBuild = () => resolve(new Response(JSON.stringify(mapFixture.build_response), { status: 200 }));
        });
      }
      return new Response(JSON.stringify(mapFixture.build_response), { status: 200 });
    }
    if (options.deferFirstGet && match[2] === 'synthetic-paper' && !firstGetStarted) {
      firstGetStarted = true;
      return new Promise<Response>((resolve) => {
        releaseFirstGet = () => resolve(new Response(JSON.stringify(mapFixture.build_response), { status: 200 }));
      });
    }
    if (match[2] === 'second-paper') {
      const alternate = JSON.parse(JSON.stringify(mapFixture.build_response));
      alternate.map.sections[0].title = 'Alternate outline';
      return new Response(JSON.stringify(alternate), { status: 200 });
    }
    const response = options.invalid
      ? { status: 'ready', map: { wrong: true } }
      : options.stale
        ? { ...mapFixture.build_response, status: 'stale' }
        : built
          ? (() => {
              const saved = JSON.parse(JSON.stringify(mapFixture.build_response));
              if (latestSummary) saved.map.sections[0].last_summary = latestSummary;
              if (latestAttempt) saved.map.sections[0].latest_attempt = latestAttempt;
              return saved;
            })()
          : { status: 'not_built', map: null };
    if (options.changeRevisionAfterFirstGet && documentGetCount > 1 && response.map) {
      response.map.revision = 'c'.repeat(64);
    }
    return new Response(JSON.stringify(response), { status: 200 });
  };
  vi.stubGlobal('fetch', fakeFetch);
  return {
    mapCalls,
    summaryCalls,
    importCalls,
    canonicalHistoryGets: () => canonicalHistoryGets,
    resolveFirstGet: () => releaseFirstGet?.(),
    resolveBuild: () => releaseBuild?.(),
    resolveSummary: () => releaseSummary?.(),
    resolveImport: () => releaseImport?.(),
  };
}

async function waitForReady() {
  await waitFor(() => expect(screen.queryByText(/Connecting to your workspace/i)).not.toBeInTheDocument());
}

afterEach(() => vi.unstubAllGlobals());

describe('document map navigation', () => {
  test('section payload schema accepts stale sections returned by the backend', () => {
    const staleSection = { ...mapFixture.section_response, status: 'stale' };
    expect(mapSectionResponseSchema.safeParse(staleSection).success).toBe(true);
  });

  test('map selection is independent and builds only after an explicit request', async () => {
    const { mapCalls } = installMapApi();
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();

    await user.click(screen.getByRole('button', { name: 'Map' }));
    expect(mapCalls).toEqual([]);
    expect(screen.getByRole('button', { name: /Build outline/i })).toBeDisabled();

    const filePicker = screen.getByRole('combobox', { name: /PDF for map/i });
    expect(within(filePicker).getByRole('option', { name: /Markdown.*not supported/i })).toBeDisabled();
    expect(within(filePicker).getByRole('option', { name: /Processing.*not ready/i })).toBeDisabled();
    await user.selectOptions(filePicker, 'synthetic-paper');
    await screen.findByRole('button', { name: /Build outline/i });
    await waitFor(() => expect(mapCalls.filter((call) => call.method === 'GET')).toHaveLength(1));
    expect(mapCalls.some((call) => call.method === 'POST')).toBe(false);

    await user.click(screen.getByRole('button', { name: /Build outline/i }));
    expect(await screen.findByText('Methods')).toBeInTheDocument();
    expect(await screen.findByText('Training')).toBeInTheDocument();
    expect(mapCalls.filter((call) => call.method === 'POST')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: /Generate summary/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Attached files/i }));
    expect(screen.getByRole('checkbox', { name: 'Include Synthetic paper.pdf in chat' })).not.toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    expect(screen.getByRole('combobox', { name: /PDF for map/i })).toHaveValue('synthetic-paper');
  });

  test('file changes ignore an outstanding response from the previous file', async () => {
    const { resolveFirstGet } = installMapApi({ deferFirstGet: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    const picker = screen.getByRole('combobox', { name: /PDF for map/i });
    await user.selectOptions(picker, 'synthetic-paper');
    await waitFor(() => expect(resolveFirstGet).toBeDefined());
    await user.selectOptions(picker, 'second-paper');
    expect(await screen.findByText('Alternate outline')).toBeInTheDocument();
    resolveFirstGet();
    await waitFor(() => expect(screen.getByText('Alternate outline')).toBeInTheDocument());
    expect(screen.queryByText('Methods')).not.toBeInTheDocument();
  });

  test('a rapid second build click cannot overlap the first request', async () => {
    const { mapCalls, resolveBuild } = installMapApi({ deferBuild: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    await user.selectOptions(screen.getByRole('combobox', { name: /PDF for map/i }), 'synthetic-paper');
    await screen.findByRole('button', { name: /Build outline/i });
    const buildButton = screen.getByRole('button', { name: /Build outline/i });
    fireEvent.click(buildButton);
    fireEvent.click(buildButton);
    await waitFor(() => expect(mapCalls.filter((call) => call.method === 'POST')).toHaveLength(1));
    expect(buildButton).toBeDisabled();
    resolveBuild();
    expect(await screen.findByText('Methods')).toBeInTheDocument();
  });

  test('summary generation survives a tab return while the map refreshes and Stop is available immediately', async () => {
    const { summaryCalls, resolveSummary } = installMapApi({ deferSummary: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    await user.selectOptions(screen.getByRole('combobox', { name: /PDF for map/i }), 'synthetic-paper');
    await user.click(await screen.findByRole('button', { name: /Build outline/i }));
    await user.click((await screen.findAllByRole('button', { name: 'Select section' }))[0]);
    await user.click(screen.getByRole('button', { name: 'Generate summary' }));
    expect(screen.getByRole('button', { name: /Stop summary/i })).toBeInTheDocument();
    await waitFor(() => expect(summaryCalls).toHaveLength(1));

    await user.click(screen.getByRole('button', { name: /Attached files/i }));
    await user.click(screen.getByRole('button', { name: 'Map' }));
    expect(screen.getByRole('button', { name: /Stop summary/i })).toBeInTheDocument();
    expect(
      screen
        .getAllByRole('button', { name: /Select section/i })
        .every((button) => (button as HTMLButtonElement).disabled),
    ).toBe(true);
    resolveSummary();
    expect(await screen.findByText('Saved summary')).toBeInTheDocument();
  });

  test('file change aborts a generation and late stream events cannot replace the next outline', async () => {
    const { summaryCalls, resolveSummary } = installMapApi({ deferSummary: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    const picker = screen.getByRole('combobox', { name: /PDF for map/i });
    await user.selectOptions(picker, 'synthetic-paper');
    await user.click(await screen.findByRole('button', { name: /Build outline/i }));
    await user.click((await screen.findAllByRole('button', { name: 'Select section' }))[0]);
    fireEvent.click(screen.getByRole('button', { name: 'Generate summary' }));
    await waitFor(() => expect(summaryCalls).toHaveLength(1));
    await user.selectOptions(picker, 'second-paper');
    await waitFor(() => expect(summaryCalls[0].signal?.aborted).toBe(true));
    resolveSummary();
    expect(await screen.findByText('Alternate outline')).toBeInTheDocument();
    expect(screen.queryByText('Saved summary')).not.toBeInTheDocument();
  });

  test('topic navigation is blocked while workspace summary generation is active', async () => {
    const { summaryCalls, resolveSummary } = installMapApi({ deferSummary: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    await user.selectOptions(screen.getByRole('combobox', { name: /PDF for map/i }), 'synthetic-paper');
    await user.click(await screen.findByRole('button', { name: /Build outline/i }));
    await user.click((await screen.findAllByRole('button', { name: 'Select section' }))[0]);
    fireEvent.click(screen.getByRole('button', { name: 'Generate summary' }));
    await waitFor(() => expect(summaryCalls).toHaveLength(1));
    expect(screen.getByRole('button', { name: 'Topic B' })).toBeDisabled();
    expect(summaryCalls[0].signal?.aborted).toBe(false);
    resolveSummary();
    expect(await screen.findByText('Saved summary')).toBeInTheDocument();
  });

  test('a refreshed map revision aborts the previous revision summary', async () => {
    const { summaryCalls } = installMapApi({ deferSummary: true, changeRevisionAfterFirstGet: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    await user.selectOptions(screen.getByRole('combobox', { name: /PDF for map/i }), 'synthetic-paper');
    await user.click(await screen.findByRole('button', { name: /Build outline/i }));
    await user.click((await screen.findAllByRole('button', { name: 'Select section' }))[0]);
    fireEvent.click(screen.getByRole('button', { name: 'Generate summary' }));
    await waitFor(() => expect(summaryCalls).toHaveLength(1));
    await user.click(screen.getByRole('button', { name: /Attached files/i }));
    await user.click(screen.getByRole('button', { name: 'Map' }));
    await waitFor(() => expect(summaryCalls[0].signal?.aborted).toBe(true));
  });

  test('changing the mapped file aborts the in-flight summary and ignores its late result', async () => {
    const { summaryCalls, resolveSummary } = installMapApi({ deferSummary: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    const picker = screen.getByRole('combobox', { name: /PDF for map/i });
    await user.selectOptions(picker, 'synthetic-paper');
    await user.click(await screen.findByRole('button', { name: /Build outline/i }));
    await user.click((await screen.findAllByRole('button', { name: 'Select section' }))[0]);
    fireEvent.click(screen.getByRole('button', { name: 'Generate summary' }));
    await waitFor(() => expect(summaryCalls).toHaveLength(1));
    await user.selectOptions(picker, 'second-paper');
    await waitFor(() => expect(summaryCalls[0].signal?.aborted).toBe(true));
    resolveSummary();
    expect(await screen.findByText('Alternate outline')).toBeInTheDocument();
    expect(screen.queryByText('Saved summary')).not.toBeInTheDocument();
  });

  test('generation and named-chat import are explicit, same-tick duplicates are blocked, and the destination is captured', async () => {
    const { summaryCalls, importCalls, resolveImport } = installMapApi({ deferImport: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: /New chat/i }));
    await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Map Study');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await user.click(screen.getByRole('button', { name: 'Map' }));
    await user.selectOptions(screen.getByRole('combobox', { name: /PDF for map/i }), 'synthetic-paper');
    await user.click(await screen.findByRole('button', { name: /Build outline/i }));
    await user.click((await screen.findAllByRole('button', { name: 'Select section' }))[0]);
    const generate = screen.getByRole('button', { name: 'Generate summary' });
    fireEvent.click(generate);
    fireEvent.click(generate);
    await waitFor(() => expect(summaryCalls).toHaveLength(1));
    expect(await screen.findByText('Saved summary')).toBeInTheDocument();
    expect(screen.getByText('[S1]')).toBeInTheDocument();
    expect(screen.getAllByText('Page unknown').length).toBeGreaterThan(0);

    const add = screen.getByRole('button', { name: 'Add to “Map Study”' });
    fireEvent.click(add);
    fireEvent.click(add);
    await waitFor(() => expect(importCalls).toHaveLength(1));
    expect(importCalls[0].path).toContain('/conversations/chat-1/summary-imports');
    await user.selectOptions(screen.getByLabelText('Conversation'), 'default');
    resolveImport();
    await waitFor(() => expect(screen.queryByText('Added to “Map Study”.')).not.toBeInTheDocument());

    expect(screen.queryByText('Added to “Map Study”.')).not.toBeInTheDocument();
  });

  test('summary import adopts canonical versions without reloading over composer state', async () => {
    const { canonicalHistoryGets } = installMapApi({ versionedImport: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).not.toBeDisabled());
    const composer = screen.getByRole('textbox', { name: 'Message' });
    await user.type(composer, 'Keep this unsent note');
    await user.click(screen.getByRole('button', { name: 'Map' }));
    await user.selectOptions(screen.getByRole('combobox', { name: /PDF for map/i }), 'synthetic-paper');
    await user.click(await screen.findByRole('button', { name: /Build outline/i }));
    await user.click((await screen.findAllByRole('button', { name: 'Select section' }))[0]);
    await user.click(screen.getByRole('button', { name: 'Generate summary' }));
    await screen.findByText('Saved summary');
    await user.click(screen.getByRole('button', { name: 'Add to “Main chat”' }));
    await waitFor(() => expect(screen.getByText(/Added to “Main chat”/)).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Conversation', exact: true }));

    expect(await screen.findByText(/Saved section summary/)).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: /answer version for original question/i })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('Keep this unsent note');
    expect(canonicalHistoryGets()).toBe(1);
  });

  test('stale outline offers explicit rebuild and displays original page links', async () => {
    const { mapCalls } = installMapApi({ stale: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    await user.selectOptions(screen.getByRole('combobox', { name: /PDF for map/i }), 'synthetic-paper');

    expect(await screen.findByText(/This outline is out of date/i)).toBeInTheDocument();
    const rebuild = screen.getByRole('button', { name: /Rebuild outline/i });
    expect(rebuild).toBeEnabled();
    expect(screen.getAllByRole('link', { name: 'Page 1' })[0]).toHaveAttribute(
      'href',
      '/api/topics/topic-a/files/synthetic-paper/original#page=1',
    );
    await user.click(rebuild);
    await waitFor(() => expect(mapCalls.filter((call) => call.method === 'POST')).toHaveLength(1));
  });

  test('invalid saved map payload is shown as a retryable error', async () => {
    installMapApi({ invalid: true });
    const user = userEvent.setup();
    render(<App />);
    await waitForReady();
    await user.click(screen.getByRole('button', { name: 'Map' }));
    await user.selectOptions(screen.getByRole('combobox', { name: /PDF for map/i }), 'synthetic-paper');

    expect(await screen.findByRole('alert')).toHaveTextContent(/Invalid .*map/i);
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});
