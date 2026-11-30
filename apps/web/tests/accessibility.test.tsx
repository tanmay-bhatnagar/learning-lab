import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, test } from 'vitest';
import type { MessageRetrieval } from '../src/api/types';
import { App } from '../src/App';
import { MessageSources } from '../src/citations';
import { installFakeApi, readyFile } from './fakeApi';

beforeEach(() => {
  window.localStorage.clear();
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 900, writable: true });
});

async function renderReady() {
  installFakeApi({ files: { 'topic-a': [readyFile('file-1', 'paper-a.pdf'), readyFile('file-2', 'paper-b.pdf')] } });
  const user = userEvent.setup();
  render(<App />);
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled());
  return user;
}

const interactiveRoles = ['button', 'link', 'textbox', 'checkbox', 'combobox', 'spinbutton'] as const;

function expectEveryControlNamed() {
  for (const role of interactiveRoles) {
    for (const control of screen.queryAllByRole(role)) {
      expect(control, `${role} ${control.outerHTML.slice(0, 120)}`).toHaveAccessibleName();
    }
  }
}

describe('accessible names', () => {
  test('every control on the conversation, files and settings pages has an accessible name', async () => {
    const user = await renderReady();
    expectEveryControlNamed();

    await user.click(screen.getByRole('button', { name: /Attached files/ }));
    expect(await screen.findByRole('checkbox', { name: 'Include paper-b.pdf in chat' })).toBeInTheDocument();
    expectEveryControlNamed();

    await user.click(screen.getByRole('button', { name: 'Settings' }));
    expect(await screen.findByRole('button', { name: 'Save settings' })).toBeInTheDocument();
    expectEveryControlNamed();
  });

  test('the topic and preview dialogs are named modal dialogs with named close controls', async () => {
    const user = await renderReady();
    await user.click(screen.getByRole('button', { name: 'New topic' }));
    const topicDialog = screen.getByRole('dialog', { name: 'Make room for a new topic' });
    expect(topicDialog).toHaveAttribute('aria-modal', 'true');
    expect(within(topicDialog).getByRole('textbox', { name: 'Topic name' })).toHaveFocus();
    await user.click(within(topicDialog).getByRole('button', { name: 'Close' }));

    await user.click(screen.getByRole('button', { name: /Attached files/ }));
    await user.click((await screen.findAllByRole('button', { name: 'Inspect' }))[0]);
    const preview = await screen.findByRole('dialog', { name: 'Inspect paper-a.pdf' });
    expect(preview).toHaveAttribute('aria-modal', 'true');
    await user.click(within(preview).getByRole('button', { name: 'Close preview' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('documented accessibility gaps', () => {
  it.fails('GAP: Escape closes the new topic dialog', async () => {
    const user = await renderReady();
    await user.click(screen.getByRole('button', { name: 'New topic' }));
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it.fails('GAP: Escape closes the file preview dialog', async () => {
    const user = await renderReady();
    await user.click(screen.getByRole('button', { name: /Attached files/ }));
    await user.click((await screen.findAllByRole('button', { name: 'Inspect' }))[0]);
    await screen.findByRole('dialog', { name: 'Inspect paper-a.pdf' });
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it.fails('GAP: each Inspect button names the file it opens', async () => {
    const user = await renderReady();
    await user.click(screen.getByRole('button', { name: /Attached files/ }));
    expect(await screen.findByRole('button', { name: /Inspect paper-a\.pdf/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Inspect paper-b\.pdf/ })).toBeInTheDocument();
  });

  it.fails('GAP: the active workspace tab is exposed to assistive technology', async () => {
    const user = await renderReady();
    await user.click(screen.getByRole('button', { name: /Attached files/ }));
    const files = screen.getByRole('button', { name: /Attached files/ });
    expect(
      files.getAttribute('aria-selected') === 'true' ||
        files.getAttribute('aria-pressed') === 'true' ||
        files.hasAttribute('aria-current'),
    ).toBe(true);
  });

  it.fails('GAP: the selected topic is exposed to assistive technology', async () => {
    await renderReady();
    expect(screen.getByRole('button', { name: 'Topic A' })).toHaveAttribute('aria-current');
  });

  it.fails('BUG: citation card ids stay unique when two messages cite the same chunk', async () => {
    const retrieval: MessageRetrieval = {
      mode: 'hybrid',
      citations: [
        {
          chunk_id: 'chunk-1',
          file_id: 'file-1',
          file_name: 'paper-a.pdf',
          headings: [],
          pages: [1],
          bboxes: [],
          assets: [],
        },
      ],
    };
    const user = userEvent.setup();
    render(
      <>
        <MessageSources topic="topic-a" files={[]} retrieval={retrieval} />
        <MessageSources topic="topic-a" files={[]} retrieval={retrieval} />
      </>,
    );
    for (const toggle of screen.getAllByRole('button', { name: /Sources \(1\)/ })) await user.click(toggle);

    const ids = Array.from(document.querySelectorAll('[id]')).map((element) => element.id);
    expect(new Set(ids).size).toBe(ids.length);
  });
});
