import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { App } from '../src/App';
import { installFakeApi } from './fakeApi';

const questionId = '22222222-2222-4222-8222-222222222222';
const activePathId = '11111111-1111-4111-8111-111111111111';
const answerId = '33333333-3333-4333-8333-333333333333';
const alternateQuestionId = '44444444-4444-4444-8444-444444444444';
const alternateAnswerId = '55555555-5555-4555-8555-555555555555';
const alternatePathId = '66666666-6666-4666-8666-666666666666';
const revision = 'a'.repeat(64);

test('the existing chat Stop button aborts regeneration without changing the composer draft', async () => {
  const fake = installFakeApi({
    messages: { 'topic-a': [{ id: questionId, role: 'user', content: 'Original question' }] },
  });
  const originalFetch = fake.fetch;
  let requestSignal: AbortSignal | undefined;
  const requests: string[] = [];
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    requests.push(url);
    if (url.includes('/topics/topic-a/conversations/default/messages?include_versions=true')) {
      return new Response(
        JSON.stringify({
          messages: [{ id: questionId, role: 'user', content: 'Original question' }],
          context: {},
          session_revision: revision,
          active_path_id: activePathId,
          paths: [{ id: activePathId, message_ids: [questionId] }],
          versions: [
            {
              question_message_id: questionId,
              alternatives: [{ message_id: questionId, path_id: activePathId, status: 'saved', selected: true }],
            },
          ],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }
    if (url.endsWith('/topics/topic-a/conversations/default/reprocess')) {
      requestSignal = init?.signal as AbortSignal;
      const encoder = new TextEncoder();
      return new Response(
        new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(encoder.encode('{"type":"thinking","text":"Working"}\n'));
            controller.enqueue(encoder.encode('{"type":"token","text":"Candidate"}\n'));
            requestSignal?.addEventListener('abort', () => {
              try {
                controller.error(new DOMException('Aborted', 'AbortError'));
              } catch {
                // Stop can race stream teardown.
              }
            });
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/x-ndjson' } },
      );
    }
    return originalFetch(input, init);
  });

  const user = userEvent.setup();
  render(<App />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Topic A' })).toBeInTheDocument());
  await waitFor(() => expect(screen.getByText('Original question')).toBeInTheDocument());
  const composer = screen.getByRole('textbox', { name: 'Message' });
  await user.type(composer, 'Unsent thought');
  await user.click(screen.getByRole('button', { name: /create another answer version/i }));
  await user.clear(screen.getByRole('textbox', { name: 'Question for this answer version' }));
  await user.type(screen.getByRole('textbox', { name: 'Question for this answer version' }), 'Edited question');
  await user.click(screen.getByRole('button', { name: 'Generate answer version' }));
  await waitFor(() => expect(requestSignal).toBeDefined());

  await user.click(screen.getByRole('button', { name: 'Stop response' }));

  expect(requestSignal?.aborted).toBe(true);
  expect(composer).toHaveValue('Unsent thought');
  expect(requests.some((url) => url.endsWith('/topics/topic-a/conversations/default/chat'))).toBe(false);
});

test('selecting a saved answer version changes only the canonical path and preserves composer input', async () => {
  const fake = installFakeApi({
    messages: {
      'topic-a': [
        { id: questionId, role: 'user', content: 'Original question' },
        { id: answerId, role: 'assistant', content: 'Original answer' },
      ],
    },
  });
  const originalFetch = fake.fetch;
  const requests: { url: string; method: string; body?: Record<string, unknown> }[] = [];
  const firstHistory = {
    messages: [
      { id: questionId, role: 'user', content: 'Original question' },
      { id: answerId, role: 'assistant', content: 'Original answer' },
    ],
    context: { used: 20, limit: 4096 },
    session_revision: revision,
    active_path_id: activePathId,
    paths: [
      { id: activePathId, message_ids: [questionId, answerId] },
      {
        id: alternatePathId,
        message_ids: [alternateQuestionId, alternateAnswerId],
        origin: { path_id: activePathId, question_message_id: questionId },
      },
    ],
    versions: [
      {
        question_message_id: questionId,
        alternatives: [
          { message_id: questionId, path_id: activePathId, status: 'saved', selected: true },
          { message_id: alternateQuestionId, path_id: alternatePathId, status: 'completed', selected: false },
        ],
      },
    ],
  };
  const selectedHistory = {
    ...firstHistory,
    messages: [
      { id: alternateQuestionId, role: 'user', content: 'Edited question copy' },
      { id: alternateAnswerId, role: 'assistant', content: 'Saved alternate answer' },
    ],
    session_revision: 'b'.repeat(64),
    active_path_id: alternatePathId,
    versions: [
      {
        question_message_id: alternateQuestionId,
        alternatives: [
          { message_id: questionId, path_id: activePathId, status: 'saved', selected: false },
          { message_id: alternateQuestionId, path_id: alternatePathId, status: 'completed', selected: true },
        ],
      },
    ],
  };
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const method = (init?.method ?? 'GET').toUpperCase();
    if (url.includes('/topics/topic-a/conversations/default/messages?include_versions=true')) {
      requests.push({ url, method });
      return new Response(JSON.stringify(firstHistory), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (url.endsWith('/topics/topic-a/conversations/default/path')) {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
      requests.push({ url, method, body });
      return new Response(JSON.stringify(selectedHistory), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    requests.push({ url, method });
    return originalFetch(input, init);
  });

  const user = userEvent.setup();
  render(<App />);
  await waitFor(() => expect(screen.getByText('Original question')).toBeInTheDocument());
  const composer = screen.getByRole('textbox', { name: 'Message' });
  await user.type(composer, 'Unsent thought');
  await user.selectOptions(
    screen.getByRole('combobox', { name: /answer version for original question/i }),
    alternatePathId,
  );

  await waitFor(() => expect(screen.getByText('Edited question copy')).toBeInTheDocument());
  expect(requests.find((request) => request.method === 'PUT')?.body).toEqual({
    path_id: alternatePathId,
    session_revision: revision,
  });
  expect(requests.some((request) => request.url.endsWith('/reprocess') || request.url.endsWith('/chat'))).toBe(false);
  expect(composer).toHaveValue('Unsent thought');
});
