import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { App } from '../src/App';
import { installFakeApi } from './fakeApi';

beforeEach(() => {
  window.localStorage.clear();
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 900, writable: true });
});

afterEach(() => vi.unstubAllGlobals());

test('shows a learner-safe validation message in the new-topic modal and banner', async () => {
  const fake = installFakeApi();
  const topicName = 'Bad\u007fTopic';
  const validationMessage = 'Topic name must contain printable text.';
  const body = {
    detail: [
      {
        type: 'value_error',
        loc: ['body', 'name'],
        msg: `Value error, ${validationMessage}`,
        input: topicName,
        ctx: { error: validationMessage },
      },
    ],
  };
  const fetchApp = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    if (new URL(url, 'http://test.local').pathname === '/api/topics' && init?.method === 'POST') {
      expect(JSON.parse(String(init.body))).toEqual({ name: topicName });
      return Response.json(body, { status: 422 });
    }
    return fake.fetch(input, init);
  });
  vi.stubGlobal('fetch', fetchApp);
  const user = userEvent.setup();
  render(<App />);
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled());

  await user.click(screen.getByRole('button', { name: 'New topic' }));
  const dialog = screen.getByRole('dialog', { name: 'Make room for a new topic' });
  fireEvent.change(within(dialog).getByRole('textbox', { name: 'Topic name' }), { target: { value: topicName } });
  await user.click(within(dialog).getByRole('button', { name: 'Create topic' }));

  expect(await within(dialog).findByRole('alert')).toHaveTextContent(validationMessage);
  const alerts = screen.getAllByRole('alert');
  expect(alerts).toHaveLength(2);
  for (const alert of alerts) {
    expect(alert).toHaveTextContent(validationMessage);
    expect(alert.textContent).not.toContain(topicName);
    expect(alert.textContent).not.toContain('input');
    expect(alert.textContent).not.toContain('ctx');
  }
  expect(within(dialog).getByRole('textbox', { name: 'Topic name' })).toHaveValue(topicName);
  expect(screen.queryByRole('heading', { name: topicName })).not.toBeInTheDocument();
});
