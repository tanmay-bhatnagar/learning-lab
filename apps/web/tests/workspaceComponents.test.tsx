import { createRef } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, test, vi } from 'vitest';
import type { LabFile } from '../src/api/types';
import { FileRow } from '../src/components/FileRow';
import { FilesPanel } from '../src/components/FilesPanel';
import { NewTopicModal } from '../src/components/NewTopicModal';
import { PreviewModal } from '../src/components/PreviewModal';
import { RichText } from '../src/components/RichText';
import { Sidebar } from '../src/components/Sidebar';
import { readyFile } from './fakeApi';

const assessed = (file: LabFile): LabFile => ({
  ...file,
  extraction_diagnostics: { status: 'unassessed', note: 'Not yet reviewed.', findings: [] },
});

function rowProps(overrides: Partial<React.ComponentProps<typeof FileRow>> = {}) {
  return {
    file: readyFile('file-1', 'paper.pdf'),
    selected: false,
    busy: false,
    topicReady: true,
    onToggle: vi.fn(),
    onInspect: vi.fn(),
    ...overrides,
  };
}

describe('FileRow', () => {
  test('describes the file and reports selection and inspection', async () => {
    const props = rowProps();
    const user = userEvent.setup();
    render(<FileRow {...props} />);

    expect(screen.getByText('docling · ready · hybrid index · 3 pages · 0 visuals')).toBeInTheDocument();
    await user.click(screen.getByRole('checkbox', { name: 'Include paper.pdf in chat' }));
    await user.click(screen.getByRole('button', { name: 'Inspect paper.pdf' }));
    expect(props.onToggle).toHaveBeenCalledWith(true);
    expect(props.onInspect).toHaveBeenCalledTimes(1);
  });

  test.each([
    ['still processing', { status: 'processing' }],
    ['failed', { status: 'failed' }],
    ['reporting an error', { error: 'Docling crashed.' }],
  ])('cannot be included while %s', (_label, change) => {
    render(<FileRow {...rowProps({ file: { ...readyFile('file-1', 'paper.pdf'), ...change } })} />);
    expect(screen.getByRole('checkbox', { name: 'Include paper.pdf in chat' })).toBeDisabled();
  });

  test('cannot be included while busy or before the topic is ready', () => {
    const { rerender } = render(<FileRow {...rowProps({ busy: true })} />);
    expect(screen.getByRole('checkbox')).toBeDisabled();
    rerender(<FileRow {...rowProps({ topicReady: false })} />);
    expect(screen.getByRole('checkbox')).toBeDisabled();
  });

  test('announces extraction diagnostics, warnings and errors', () => {
    const file: LabFile = {
      ...readyFile('file-1', 'paper.pdf'),
      extraction_diagnostics: {
        status: 'suspected_limitation',
        note: 'Tables may be incomplete.',
        findings: ['Page 2 table lost columns.'],
      },
      warnings: ['OCR confidence was low.'],
      error: 'Figure extraction failed.',
    };
    const { container } = render(<FileRow {...rowProps({ file })} />);

    expect(container.querySelector('p ul')).toBeNull();
    const statuses = screen.getAllByRole('status').map((element) => element.textContent);
    expect(statuses[0]).toContain('Extraction: suspected limitation.');
    expect(statuses[0]).toContain('Tables may be incomplete.');
    expect(statuses[0]).toContain('Page 2 table lost columns.');
    expect(statuses).toContain('OCR confidence was low.');
    expect(screen.getByText('Figure extraction failed.')).toBeInTheDocument();
    expect(screen.queryByText(/fidelity unassessed/)).not.toBeInTheDocument();
  });

  test('flags a ready legacy record that was never assessed', () => {
    const { rerender } = render(<FileRow {...rowProps()} />);
    expect(screen.getByRole('status')).toHaveTextContent('Extraction fidelity unassessed for this saved record.');
    rerender(<FileRow {...rowProps({ file: assessed(readyFile('file-1', 'paper.pdf')) })} />);
    expect(screen.queryByText(/fidelity unassessed/)).not.toBeInTheDocument();
  });
});

function panelProps(overrides: Partial<React.ComponentProps<typeof FilesPanel>> = {}) {
  return {
    files: [assessed(readyFile('file-1', 'a.pdf')), assessed(readyFile('file-2', 'b.pdf'))],
    selected: ['file-2'],
    parser: 'docling',
    busy: false,
    topicReady: true,
    uploading: false,
    dragging: false,
    dropBlocked: false,
    dropFeedback: '',
    uploadBlocked: null,
    dragDepthRef: createRef<number>() as React.RefObject<number>,
    onParserChange: vi.fn(),
    onToggleFile: vi.fn(),
    onInspect: vi.fn(),
    onUploadClick: vi.fn(),
    onDrop: vi.fn(),
    setDragging: vi.fn(),
    setDropBlocked: vi.fn(),
    showDropFeedback: vi.fn(),
    onReturnToChat: vi.fn(),
    onRefreshFiles: vi.fn(),
    ...overrides,
  };
}

describe('FilesPanel', () => {
  test('lists files with their selection and routes each action to its file', async () => {
    const props = panelProps();
    const user = userEvent.setup();
    render(<FilesPanel {...props} />);

    expect(screen.getByRole('checkbox', { name: 'Include a.pdf in chat' })).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Include b.pdf in chat' })).toBeChecked();
    expect(screen.getByText('1 selected for your next message')).toBeInTheDocument();

    await user.click(screen.getByRole('checkbox', { name: 'Include a.pdf in chat' }));
    await user.click(screen.getAllByRole('button', { name: /Inspect b\.pdf/ })[0]);
    await user.selectOptions(screen.getByRole('combobox', { name: 'PDF parser' }), 'markitdown');
    await user.click(screen.getByRole('button', { name: /Drop PDFs here or click to browse/ }));
    await user.click(screen.getByRole('button', { name: 'Return to conversation →' }));
    await user.click(screen.getByRole('button', { name: 'Refresh files' }));

    expect(props.onToggleFile).toHaveBeenCalledWith('file-1', true);
    expect(props.onInspect).toHaveBeenCalledWith(props.files[1]);
    expect(props.onParserChange).toHaveBeenCalledWith('markitdown');
    expect(props.onUploadClick).toHaveBeenCalledTimes(1);
    expect(props.onReturnToChat).toHaveBeenCalledTimes(1);
    expect(props.onRefreshFiles).toHaveBeenCalledTimes(1);
  });

  test('hides the selection footer when there are no files', () => {
    render(<FilesPanel {...panelProps({ files: [], selected: [] })} />);
    expect(screen.queryByText(/selected for your next message/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Refresh files' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Drop PDFs here/ })).toBeEnabled();
  });

  test('busy locks the parser, upload zone and refresh but not navigation back to chat', () => {
    render(<FilesPanel {...panelProps({ busy: true })} />);
    expect(screen.getByRole('combobox', { name: 'PDF parser' })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Drop PDFs here/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Refresh files' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Return to conversation →' })).toBeEnabled();
  });

  test.each([
    [{ dragging: true }, 'Release to add your PDFs'],
    [{ dropBlocked: true }, 'PDFs only — fix the issue below'],
    [{ uploading: true }, 'Uploading & parsing your PDF…'],
  ])('the upload zone reflects %o', (state, label) => {
    render(<FilesPanel {...panelProps(state)} />);
    expect(screen.getByRole('button', { name: new RegExp(label) })).toBeInTheDocument();
  });
});

describe('Sidebar', () => {
  function sidebarProps(overrides: Partial<React.ComponentProps<typeof Sidebar>> = {}) {
    return {
      page: 'workspace' as const,
      topics: [
        { id: 'topic-a', name: 'Topic A' },
        { id: 'topic-b', name: 'Topic B' },
      ],
      topic: 'topic-a',
      loading: false,
      busy: false,
      onWorkspace: vi.fn(),
      onSettings: vi.fn(),
      onProficiency: vi.fn(),
      onNewTopic: vi.fn(),
      onSelectTopic: vi.fn(),
      ...overrides,
    };
  }

  test('routes navigation, topic selection and topic creation', async () => {
    const props = sidebarProps();
    const user = userEvent.setup();
    render(<Sidebar {...props} />);

    await user.click(screen.getByRole('link', { name: /Learning Lab/ }));
    await user.click(screen.getByRole('button', { name: 'Settings' }));
    await user.click(screen.getByRole('button', { name: 'My proficiency' }));
    await user.click(screen.getByRole('button', { name: 'Topic B' }));
    await user.click(screen.getByRole('button', { name: 'Create topic' }));
    await user.click(screen.getByRole('button', { name: 'New topic' }));

    expect(props.onWorkspace).toHaveBeenCalledTimes(1);
    expect(props.onSettings).toHaveBeenCalledTimes(1);
    expect(props.onProficiency).toHaveBeenCalledTimes(1);
    expect(props.onSelectTopic).toHaveBeenCalledWith('topic-b');
    expect(props.onNewTopic).toHaveBeenCalledTimes(2);
  });

  test('busy locks topic changes and creation but not page navigation', () => {
    render(<Sidebar {...sidebarProps({ busy: true })} />);
    for (const name of ['Topic A', 'Topic B', 'Create topic', 'New topic']) {
      expect(screen.getByRole('button', { name })).toBeDisabled();
    }
    for (const name of ['Conversations', 'My proficiency', 'Settings']) {
      expect(screen.getByRole('button', { name })).toBeEnabled();
    }
  });

  test('shows the empty invitation only after topics have loaded', () => {
    const { rerender } = render(<Sidebar {...sidebarProps({ topics: [], topic: '', loading: true })} />);
    expect(screen.queryByText(/Create a topic to begin/)).not.toBeInTheDocument();
    rerender(<Sidebar {...sidebarProps({ topics: [], topic: '' })} />);
    expect(screen.getByText('Give your next question a home. Create a topic to begin.')).toBeInTheDocument();
  });
});

describe('NewTopicModal', () => {
  const modalProps = {
    name: '',
    creating: false,
    error: '',
    onChange: vi.fn(),
    onClose: vi.fn(),
    onSubmit: vi.fn((event: React.FormEvent) => event.preventDefault()),
  };

  test('is a named modal dialog that focuses the topic name', () => {
    render(<NewTopicModal {...modalProps} />);
    const dialog = screen.getByRole('dialog', { name: 'Make room for a new topic' });
    expect(dialog).toHaveAttribute('aria-modal', 'true');
    const name = within(dialog).getByRole('textbox', { name: 'Topic name' });
    expect(name).toHaveFocus();
    expect(name).toBeRequired();
    expect(name).toHaveAttribute('maxlength', '120');
  });

  test('allows creation only for a non-blank name when idle', () => {
    const { rerender } = render(<NewTopicModal {...modalProps} name="  " />);
    expect(screen.getByRole('button', { name: 'Create topic' })).toBeDisabled();
    rerender(<NewTopicModal {...modalProps} name="Optics" />);
    expect(screen.getByRole('button', { name: 'Create topic' })).toBeEnabled();
    rerender(<NewTopicModal {...modalProps} name="Optics" creating />);
    expect(screen.getByRole('button', { name: 'Create topic' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled();
  });

  test('announces a creation error', () => {
    render(<NewTopicModal {...modalProps} name="Optics" error="Topic already exists." />);
    expect(screen.getByRole('alert')).toHaveTextContent('Topic already exists.');
  });
});

describe('PreviewModal', () => {
  const file = readyFile('file 1', 'paper.pdf');
  const previewProps = {
    topic: 'topic a',
    file,
    tab: 'markdown' as const,
    markdown: '',
    loading: false,
    error: '',
    onTab: vi.fn(),
    onClose: vi.fn(),
  };

  test.each([
    [{ loading: true }, 'Loading Markdown…'],
    [{ error: 'Markdown is missing.' }, 'Markdown is missing.'],
    [{}, 'No Markdown content is available yet.'],
    [{ markdown: '# Parsed heading' }, 'Parsed heading'],
  ])('shows the Markdown tab state %o', (state, text) => {
    render(<PreviewModal {...previewProps} {...state} />);
    expect(screen.getByRole('dialog', { name: 'Inspect paper.pdf' })).toHaveTextContent(text);
  });

  test('announces a Markdown load error', () => {
    render(<PreviewModal {...previewProps} error="Markdown is missing." />);
    expect(screen.getByRole('alert')).toHaveTextContent('Markdown is missing.');
  });

  test('the original tab embeds and links the encoded original PDF', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<PreviewModal {...previewProps} />);
    await user.click(screen.getByRole('button', { name: 'Original PDF' }));
    await user.click(screen.getByRole('button', { name: 'Close preview' }));
    expect(previewProps.onTab).toHaveBeenCalledWith('original');
    expect(previewProps.onClose).toHaveBeenCalledTimes(1);

    rerender(<PreviewModal {...previewProps} tab="original" markdown="# Hidden" />);
    const frame = screen.getByTitle('Original PDF: paper.pdf');
    expect(frame).toHaveAttribute('src', '/api/topics/topic%20a/files/file%201/original');
    const link = screen.getByRole('link', { name: /Open PDF/ });
    expect(link).toHaveAttribute('href', '/api/topics/topic%20a/files/file%201/original');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.queryByText('Hidden')).not.toBeInTheDocument();
  });
});

describe('RichText', () => {
  test('renders GitHub-flavoured Markdown', () => {
    render(<RichText text={'| A | B |\n| - | - |\n| 1 | 2 |\n\n- [x] done\n\n~~old~~'} />);
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: '2' })).toBeInTheDocument();
    expect(screen.getByRole('checkbox')).toBeChecked();
    expect(document.querySelector('del')).toHaveTextContent('old');
  });

  test('drops raw HTML instead of rendering it', () => {
    const { container } = render(<RichText text={'Safe <script>alert(1)</script><b>bold</b> text'} />);
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('b')).toBeNull();
    expect(container.textContent).not.toMatch(/<\/?(script|b)>/);
    expect(container).toHaveTextContent('Safe alert(1)bold text');
  });

  test('opens links in a new tab without opener access and neutralises script URLs', () => {
    render(<RichText text={'[docs](https://example.com/docs) and [bad](javascript:alert(1))'} />);
    const docs = screen.getByRole('link', { name: 'docs' });
    expect(docs).toHaveAttribute('href', 'https://example.com/docs');
    expect(docs).toHaveAttribute('target', '_blank');
    expect(docs).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getByText('bad').closest('a')?.getAttribute('href') ?? '').not.toMatch(/javascript:/i);
  });

  test('replaces images with a textual placeholder instead of loading them', () => {
    const { container } = render(<RichText text={'![Figure 2](https://example.com/f.png) ![](x.png)'} />);
    expect(container.querySelector('img')).toBeNull();
    expect(container).toHaveTextContent('[Image: Figure 2]');
    expect(container).toHaveTextContent('[Image: embedded image]');
  });
});
