import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { App } from '../src/App';
import { createFakeApi } from './fakeApi';

const savedProgress = (revision: number, progress: string) => ({
  version: 1,
  revision,
  updated_at: revision ? '2026-10-20T12:30:00Z' : null,
  progress,
});

describe('topic progress workspace panel', () => {
  afterEach(() => vi.unstubAllGlobals());

  test('drafts from the selected canonical path with its exact saved message identities', async () => {
    const questionId = '22222222-2222-4222-8222-222222222222';
    const answerId = '33333333-3333-4333-8333-333333333333';
    const pathId = '11111111-1111-4111-8111-111111111111';
    const sessionRevision = 'a'.repeat(64);
    const messages = [
      { id: questionId, role: 'user', content: 'What does this proof establish?' },
      { id: answerId, role: 'assistant', content: 'It establishes the stated bound.' },
    ];
    const fake = createFakeApi({ messages: { 'topic-a': messages } });
    let draftBody: Record<string, unknown> | null = null;
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      const parsed = new URL(url, 'http://test.local');
      if (
        parsed.pathname === '/api/topics/topic-a/conversations/default/messages' &&
        parsed.searchParams.get('include_versions') === 'true'
      ) {
        return new Response(
          JSON.stringify({
            messages,
            context: { used: 20, limit: 4096 },
            session_revision: sessionRevision,
            active_path_id: pathId,
            paths: [{ id: pathId, message_ids: [questionId, answerId] }],
            versions: [],
          }),
          { status: 200 },
        );
      }
      if (parsed.pathname === '/api/topics/topic-a/progress') {
        return new Response(JSON.stringify(savedProgress(2, 'Saved note.')), { status: 200 });
      }
      if (parsed.pathname === '/api/topics/topic-a/progress/draft') {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        draftBody = body;
        return new Response(
          JSON.stringify({
            revision: body.expected_revision,
            progress: 'Draft from this selected answer path.',
            start_index: body.start_index,
            end_index: body.end_index,
            path_id: body.path_id,
            session_revision: body.session_revision,
            message_ids: body.message_ids,
          }),
          { status: 200 },
        );
      }
      return fake.fetch(input, init);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Topic A' })).toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).not.toBeDisabled());
    await user.click(screen.getByRole('button', { name: /Topic progress/i }));
    await screen.findByRole('textbox', { name: /Topic progress/i });
    await user.click(screen.getByRole('button', { name: /Draft from this chat/i }));

    await waitFor(() => expect(draftBody).not.toBeNull());
    expect(draftBody).toMatchObject({
      conversation_id: 'default',
      expected_revision: 2,
      start_index: 0,
      end_index: 2,
      path_id: pathId,
      session_revision: sessionRevision,
      message_ids: [questionId, answerId],
    });
  });

  test('drafts from the selected saved messages, keeps the result unsaved until explicit Save', async () => {
    const fake = createFakeApi({
      messages: {
        'topic-a': [
          { role: 'user', content: 'I learned the basics of Python.' },
          { role: 'assistant', content: 'We discussed variables and functions.' },
          { role: 'user', content: 'This last turn was interrupted.' },
          { role: 'assistant', content: 'Partial answer', incomplete: true },
        ],
      },
    });
    const progressRequests: Array<{ method: string; body?: Record<string, unknown> }> = [];
    let progress = savedProgress(1, 'I know variables already.');
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (new URL(url, 'http://test.local').pathname === '/api/topics/topic-a/progress') {
        const method = (init?.method ?? 'GET').toUpperCase();
        const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : undefined;
        progressRequests.push({ method, body });
        if (method === 'GET') return new Response(JSON.stringify(progress), { status: 200 });
        if (method === 'PUT') {
          progress = savedProgress(progress.revision + 1, String(body?.progress ?? ''));
          return new Response(JSON.stringify(progress), { status: 200 });
        }
      }
      if (new URL(url, 'http://test.local').pathname === '/api/topics/topic-a/progress/draft') {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        progressRequests.push({ method: 'POST', body });
        return new Response(
          JSON.stringify({
            revision: body.expected_revision,
            progress: 'Drafted understanding from this conversation.',
            start_index: body.start_index,
            end_index: body.end_index,
          }),
          { status: 200 },
        );
      }
      return fake.fetch(input, init);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Topic A' })).toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).not.toBeDisabled());
    await user.click(screen.getByRole('button', { name: /Topic progress/i }));

    expect(await screen.findByRole('textbox', { name: /Topic progress/i })).toHaveValue('I know variables already.');
    expect(screen.getByRole('spinbutton', { name: /Last message/i })).toHaveAttribute('max', '2');
    expect(screen.getByRole('spinbutton', { name: /First message/i })).toHaveValue(1);
    expect(screen.getByRole('spinbutton', { name: /Last message/i })).toHaveValue(2);
    await user.clear(screen.getByRole('spinbutton', { name: /First message/i }));
    await user.type(screen.getByRole('spinbutton', { name: /First message/i }), '1');
    await user.click(screen.getByRole('button', { name: /Draft from this chat/i }));

    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: /Topic progress/i })).toHaveValue(
        'Drafted understanding from this conversation.',
      ),
    );
    expect(progressRequests.find((request) => request.method === 'POST')?.body).toMatchObject({
      conversation_id: 'default',
      expected_revision: 1,
      start_index: 0,
      end_index: 2,
      model: 'qwen3.5:9b-q4_K_M',
      context_limit: 32768,
    });
    expect(progressRequests.some((request) => request.method === 'PUT')).toBe(false);

    await user.click(screen.getByRole('button', { name: 'New chat' }));
    await user.type(screen.getByRole('textbox', { name: 'Conversation title' }), 'Later chat');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Conversation' })).toHaveValue('chat-1'));
    expect(screen.getByText('Drafted from messages 1–2 in Main chat.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Save progress' }));
    await waitFor(() => expect(progressRequests.some((request) => request.method === 'PUT')).toBe(true));
    expect(progressRequests.find((request) => request.method === 'PUT')?.body).toEqual({
      expected_revision: 1,
      progress: 'Drafted understanding from this conversation.',
    });
    expect(progress).toMatchObject({ revision: 2, progress: 'Drafted understanding from this conversation.' });
  });

  test('does not draft a range containing the user message from an interrupted turn', async () => {
    const fake = createFakeApi({
      messages: {
        'topic-a': [
          { role: 'user', content: 'Complete question.' },
          { role: 'assistant', content: 'Complete answer.' },
          { role: 'user', content: 'Interrupted question.' },
          { role: 'assistant', content: 'Partial answer.', incomplete: true },
          { role: 'user', content: 'Later completed question.' },
          { role: 'assistant', content: 'Later completed answer.' },
        ],
      },
    });
    let draftRequests = 0;
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      const path = new URL(url, 'http://test.local').pathname;
      if (path === '/api/topics/topic-a/progress') {
        return new Response(JSON.stringify(savedProgress(1, 'Saved note')), { status: 200 });
      }
      if (path === '/api/topics/topic-a/progress/draft') {
        draftRequests += 1;
        return new Response('{}', { status: 200 });
      }
      return fake.fetch(input, init);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Topic A' })).toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).not.toBeDisabled());
    await user.click(screen.getByRole('button', { name: /Topic progress/i }));
    await screen.findByRole('textbox', { name: /Topic progress/i });
    expect(screen.getByRole('spinbutton', { name: /First message/i })).toHaveValue(5);
    expect(screen.getByRole('spinbutton', { name: /Last message/i })).toHaveValue(6);
    await user.clear(screen.getByRole('spinbutton', { name: /First message/i }));
    await user.type(screen.getByRole('spinbutton', { name: /First message/i }), '3');
    await user.clear(screen.getByRole('spinbutton', { name: /Last message/i }));
    await user.type(screen.getByRole('spinbutton', { name: /Last message/i }), '3');
    await user.click(screen.getByRole('button', { name: /Draft from this chat/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/interrupted answer/i);
    expect(draftRequests).toBe(0);
  });

  test('keeps the editor unavailable until the initial saved note has loaded', async () => {
    const fake = createFakeApi();
    let releaseProgress: (() => void) | undefined;
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (new URL(url, 'http://test.local').pathname === '/api/topics/topic-a/progress') {
        await new Promise<void>((resolve) => (releaseProgress = resolve));
        return new Response(JSON.stringify(savedProgress(2, 'Loaded note')), { status: 200 });
      }
      return fake.fetch(input, init);
    });

    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).not.toBeDisabled());
    await user.click(screen.getByRole('button', { name: /Topic progress/i }));

    expect(await screen.findByRole('textbox', { name: /Topic progress/i })).toBeDisabled();
    releaseProgress?.();
    await waitFor(() => expect(screen.getByRole('textbox', { name: /Topic progress/i })).toHaveValue('Loaded note'));
  });
});
