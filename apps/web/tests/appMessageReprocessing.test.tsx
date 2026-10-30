import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { App } from '../src/App';
import { installFakeApi } from './fakeApi';

const questionId = '22222222-2222-4222-8222-222222222222';
const activePathId = '11111111-1111-4111-8111-111111111111';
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
