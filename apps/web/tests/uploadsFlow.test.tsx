import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { App } from '../src/App';
import { MAX_PDF_BYTES } from '../src/uploads';
import { installFakeApi, pdfFile, settle } from './fakeApi';

const uploadRoute = { method: 'POST', path: '/topics/topic-a/files' };

beforeEach(() => {
  window.localStorage.clear();
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 900, writable: true });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function renderFilesTab() {
  const user = userEvent.setup();
  const view = render(<App />);
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled());
  await user.click(within(tabs()).getByRole('button', { name: /Attached files/i }));
  await screen.findByRole('heading', { name: 'Your reading material' });
  return { user, view };
}

function tabs(): HTMLElement {
  const element = document.querySelector('.tabs');
  if (!(element instanceof HTMLElement)) throw new Error('Workspace tabs missing');
  return element;
}

function uploadZone() {
  return screen.getByRole('button', { name: /Drop PDFs here|Uploading & parsing|PDFs only|Release to add/ });
}

function chooseFiles(files: File[]) {
  const input = document.querySelector('input[type="file"]');
  if (!(input instanceof HTMLInputElement)) throw new Error('Upload input missing');
  fireEvent.change(input, { target: { files } });
}

function sized(file: File, size: number): File {
  Object.defineProperty(file, 'size', { configurable: true, value: size });
  return file;
}

describe('PDF upload flows', () => {
  test('uploads with the parser chosen on the files page and appends a selectable file', async () => {
    const fake = installFakeApi();
    const { user } = await renderFilesTab();
    await user.selectOptions(screen.getByRole('combobox', { name: 'PDF parser' }), 'markitdown');

    chooseFiles([pdfFile('fresh.pdf')]);

    expect(await screen.findByRole('checkbox', { name: 'Include fresh.pdf in chat' })).toBeEnabled();
    const [upload] = fake.requestsTo(uploadRoute);
    expect(upload.body).toBeInstanceOf(FormData);
    expect((upload.body as FormData).get('parser')).toBe('markitdown');
    expect((upload.body as FormData).get('file')).toMatchObject({ name: 'fresh.pdf' });
    expect(within(tabs()).getByRole('button', { name: /Attached files/i })).toHaveTextContent('2');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('shows the uploading state and blocks other actions until the server answers', async () => {
    const fake = installFakeApi();
    const { user } = await renderFilesTab();
    const held = fake.pauseNext(uploadRoute);

    chooseFiles([pdfFile('slow.pdf')]);
    await held.reached;

    expect(await screen.findByText('Uploading & parsing your PDF…')).toBeInTheDocument();
    expect(uploadZone()).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add PDF' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Topic B' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Create topic' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Refresh files' })).toBeDisabled();
    await user.click(within(tabs()).getByRole('button', { name: /Conversation/i }));
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeDisabled();

    held.release();
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled());
    expect(screen.getByRole('button', { name: 'Topic B' })).toBeEnabled();
    await user.click(within(tabs()).getByRole('button', { name: /Attached files/i }));
    expect(screen.getByText('slow.pdf')).toBeInTheDocument();
    expect(uploadZone()).toHaveTextContent('Drop PDFs here or click to browse');
  });

  test.each([
    [
      'a non-PDF filename',
      () => new File(['%PDF-1.4'], 'notes.txt', { type: 'text/plain' }),
      /“notes\.txt” is not a PDF/,
    ],
    ['a PDF name with a non-PDF type', () => new File(['%PDF-1.4'], 'image.pdf', { type: 'image/png' }), /not a PDF/],
    ['an empty file', () => new File([], 'empty.pdf', { type: 'application/pdf' }), /“empty\.pdf” is empty/],
    ['a file over 25 MiB', () => sized(pdfFile('big.pdf'), MAX_PDF_BYTES + 1), /exceeds the 25 MiB PDF limit/],
    ['a file without a PDF header', () => pdfFile('fake.pdf', 'hello world'), /does not have a valid PDF header/],
  ])('rejects %s in the browser without contacting the server', async (_case, makeFile, message) => {
    const fake = installFakeApi();
    await renderFilesTab();

    chooseFiles([makeFile()]);

    await waitFor(() => expect(screen.getByText(message, { selector: '#drop-feedback' })).toBeInTheDocument());
    expect(screen.getByText(message, { selector: '.banner span' })).toBeInTheDocument();
    expect(uploadZone()).toHaveAttribute('aria-describedby', 'drop-feedback');
    expect(uploadZone()).toHaveTextContent('PDFs only — fix the issue below');
    expect(fake.requestsTo(uploadRoute)).toHaveLength(0);
    expect(uploadZone()).toBeEnabled();
  });

  test.each([
    ['a non-PDF', () => new File(['hello'], 'notes.txt', { type: 'text/plain' }), /not a PDF/],
    ['an oversize PDF', () => sized(pdfFile('big.pdf'), MAX_PDF_BYTES + 1), /25 MiB/],
  ])('rejects %s dropped on the upload zone without contacting the server', async (_case, makeFile, message) => {
    const fake = installFakeApi();
    await renderFilesTab();

    fireEvent.drop(uploadZone(), { dataTransfer: { files: [makeFile()], types: ['Files'] } });

    expect(await screen.findByText(message, { selector: '#drop-feedback' })).toBeInTheDocument();
    await settle();
    expect(fake.requestsTo(uploadRoute)).toHaveLength(0);
  });

  test('accepts a PDF of exactly 25 MiB', async () => {
    const fake = installFakeApi();
    await renderFilesTab();

    chooseFiles([sized(pdfFile('limit.pdf'), MAX_PDF_BYTES)]);

    expect(await screen.findByText('limit.pdf')).toBeInTheDocument();
    expect(fake.requestsTo(uploadRoute)).toHaveLength(1);
  });

  test('validates the whole batch before uploading any file', async () => {
    const fake = installFakeApi();
    await renderFilesTab();

    chooseFiles([pdfFile('good.pdf'), new File(['x'], 'notes.txt', { type: 'text/plain' })]);

    await screen.findByText(/“notes\.txt” is not a PDF/, { selector: '#drop-feedback' });
    await settle();
    expect(fake.requestsTo(uploadRoute)).toHaveLength(0);
    expect(screen.queryByText('good.pdf')).not.toBeInTheDocument();
  });

  test('shows the server detail for a rejected upload and lets the next upload proceed', async () => {
    const fake = installFakeApi();
    await renderFilesTab();
    fake.failNext(uploadRoute, 400, 'Conversion failed: synthetic parser error.');

    chooseFiles([pdfFile('broken.pdf')]);

    expect(
      await screen.findByText('Conversion failed: synthetic parser error.', { selector: '#drop-feedback' }),
    ).toBeInTheDocument();
    expect(screen.getByText('Conversion failed: synthetic parser error.', { selector: '.banner span' })).toBeVisible();
    expect(screen.queryByText('broken.pdf')).not.toBeInTheDocument();
    await waitFor(() => expect(uploadZone()).toBeEnabled());

    chooseFiles([pdfFile('retry.pdf')]);
    expect(await screen.findByText('retry.pdf')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/Conversion failed/)).not.toBeInTheDocument());
  });

  test('uploads a batch one file at a time and keeps earlier files when a later one fails', async () => {
    const fake = installFakeApi();
    await renderFilesTab();
    const first = fake.pauseNext(uploadRoute);

    chooseFiles([pdfFile('first.pdf'), pdfFile('second.pdf'), pdfFile('third.pdf')]);
    await first.reached;
    await settle();
    expect(fake.requestsTo(uploadRoute)).toHaveLength(1);

    fake.failNext(uploadRoute, 413, 'second.pdf is too large for the server.');
    first.release();

    expect(
      await screen.findByText('second.pdf is too large for the server.', { selector: '#drop-feedback' }),
    ).toBeInTheDocument();
    expect(screen.getByText('first.pdf')).toBeInTheDocument();
    expect(screen.queryByText('second.pdf')).not.toBeInTheDocument();
    await settle();
    expect(fake.requestsTo(uploadRoute)).toHaveLength(2);
    expect(screen.queryByText('third.pdf')).not.toBeInTheDocument();
  });

  test('unmounting aborts the in-flight upload and starts no later file in the batch', async () => {
    const fake = installFakeApi();
    const { view } = await renderFilesTab();
    const first = fake.pauseNext(uploadRoute);

    chooseFiles([pdfFile('first.pdf'), pdfFile('second.pdf')]);
    await first.reached;
    view.unmount();
    first.release();
    await settle();

    expect(fake.requestsTo(uploadRoute)).toHaveLength(1);
    expect(fake.files['topic-a'].map((file) => file.name)).toEqual(['paper-a.pdf']);
  });

  test('dragging files while another action runs explains why the drop is refused', async () => {
    const fake = installFakeApi();
    const user = userEvent.setup();
    render(<App />);
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Message' })).toBeEnabled());
    fake.pauseNextChatStream();
    await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Keep the model busy');
    await user.click(screen.getByRole('button', { name: 'Send message' }));
    await screen.findByRole('button', { name: 'Stop response' });
    await user.click(within(tabs()).getByRole('button', { name: /Attached files/i }));

    const page = document.querySelector('.files-page') as HTMLElement;
    fireEvent.dragEnter(page, { dataTransfer: { types: ['Files'] } });

    expect(uploadZone()).toHaveTextContent('PDFs only — fix the issue below');
    expect(page).toHaveClass('drop-rejected');
    expect(screen.getByText('Finish the current action before adding files.')).toHaveAttribute('role', 'alert');
    fireEvent.dragLeave(page, { dataTransfer: { types: ['Files'] } });
    expect(page).not.toHaveClass('drop-rejected');
    fireEvent.drop(page, { dataTransfer: { files: [pdfFile('refused.pdf')], types: ['Files'] } });
    await settle();
    expect(fake.requestsTo(uploadRoute)).toHaveLength(0);
    fake.releaseChatStream();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Topic B' })).toBeEnabled());
  });

  test('a drag carrying no files neither highlights nor blocks the page', async () => {
    installFakeApi();
    await renderFilesTab();
    const page = document.querySelector('.files-page') as HTMLElement;

    fireEvent.dragEnter(page, { dataTransfer: { types: ['text/plain'] } });

    expect(page).not.toHaveClass('dragging');
    expect(page).not.toHaveClass('drop-rejected');
    expect(uploadZone()).toHaveTextContent('Drop PDFs here or click to browse');
  });
});
