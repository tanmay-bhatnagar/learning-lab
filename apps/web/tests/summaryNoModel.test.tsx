import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import { App } from '../src/App';
import { installFakeApi } from './fakeApi';
import mapFixture from './fixtures/documentMapApi.json';

test('summary generation is refused with actionable guidance when no model is available', async () => {
  const base = installFakeApi({
    models: [],
    files: {
      'topic-a': [
        {
          id: 'synthetic-paper',
          name: 'Synthetic paper.pdf',
          status: 'ready',
          parser: 'docling',
          docling_name: 'synthetic-paper.docling.json',
        },
      ],
    },
  });
  const calls: string[] = [];
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    calls.push(path);
    if (path.endsWith('/files/synthetic-paper/map')) {
      return new Response(JSON.stringify(mapFixture.build_response), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return base.fetch(input, init);
  });

  const user = userEvent.setup();
  render(<App />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Map' })).toBeEnabled());
  await user.click(screen.getByRole('button', { name: 'Map' }));
  await user.selectOptions(screen.getByRole('combobox', { name: 'PDF for map' }), 'synthetic-paper');
  await user.click((await screen.findAllByRole('button', { name: 'Select section' }))[0]);

  const generate = await screen.findByRole('button', { name: 'Generate summary' });
  expect(generate).toBeDisabled();
  expect(screen.getByRole('alert')).toHaveTextContent(/choose a model in settings/i);
  const before = calls.length;
  await user.click(generate);
  expect(calls).toHaveLength(before);
});
