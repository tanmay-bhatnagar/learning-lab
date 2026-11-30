import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, test } from 'vitest';
import type { Citation, LabFile, MessageRetrieval } from '../src/api/types';
import { MessageSources } from '../src/citations';
import { readyFile } from './fakeApi';

const citation = (overrides: Partial<Citation> = {}): Citation => ({
  chunk_id: 'chunk-1',
  file_id: 'file-1',
  file_name: 'paper-a.pdf',
  headings: ['Methods'],
  pages: [2],
  bboxes: [],
  assets: [],
  ...overrides,
});

const retrieval = (citations: Citation[], extra: Partial<MessageRetrieval> = {}): MessageRetrieval => ({
  mode: 'hybrid',
  citations,
  ...extra,
});

const threePageFile = (): LabFile => ({
  ...readyFile('file-1', 'paper-a.pdf'),
  page_count: 3,
  assets: [1, 2, 3].map((page) => ({
    id: `page_${page}`,
    name: `file-1.page_${page}.png`,
    kind: 'page' as const,
    page,
    bbox: null,
    caption: null,
    doc_ref: null,
  })),
});

async function openSources(files: LabFile[], value: MessageRetrieval) {
  const user = userEvent.setup();
  render(<MessageSources topic="topic a" files={files} retrieval={value} />);
  const toggle = screen.getByRole('button', { name: /Sources/ });
  await user.click(toggle);
  return { user, toggle };
}

describe('MessageSources', () => {
  test('renders nothing when a reply has no citations or warning', () => {
    const { container } = render(<MessageSources topic="topic-a" files={[]} retrieval={retrieval([])} />);
    expect(container).toBeEmptyDOMElement();
  });

  test('a collapsed toggle expands to the cited sources and collapses again', async () => {
    const user = userEvent.setup();
    render(
      <MessageSources topic="topic-a" files={[]} retrieval={retrieval([citation(), citation({ chunk_id: 'c2' })])} />,
    );
    const toggle = screen.getByRole('button', { name: /Sources \(2\)/ });

    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(document.getElementById(toggle.getAttribute('aria-controls')!)).toBeInTheDocument();
    expect(screen.getAllByRole('article')).toHaveLength(2);
    await user.click(toggle);
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
  });

  test('labels each card with its source and links available pages of a ready file', async () => {
    await openSources(
      [threePageFile()],
      retrieval([citation({ source_label: '[S1]', pages: [3, 2, 2], chunk_index: 4, text: 'Quoted evidence.' })]),
    );

    const card = screen.getByRole('article', { name: '[S1] paper-a.pdf' });
    expect(card).toHaveTextContent('Methods');
    expect(card).toHaveTextContent('Chunk 5');
    expect(card).toHaveTextContent('Quoted evidence.');
    const links = within(card).getAllByRole('link');
    expect(links.map((link) => link.textContent)).toEqual(['Page 2', 'Page 3']);
    expect(links[0].getAttribute('href')).toContain('/topics/topic%20a/files/file-1/original');
    expect(links[0]).toHaveAttribute('target', '_blank');
    expect(links[0]).toHaveAttribute('rel', 'noopener noreferrer');
  });

  test('marks pages beyond a fully rendered document as unavailable instead of linking them', async () => {
    await openSources([threePageFile()], retrieval([citation({ pages: [2, 9] })]));
    const card = screen.getByRole('article');
    expect(
      within(card)
        .getAllByRole('link')
        .map((link) => link.textContent),
    ).toEqual(['Page 2']);
    expect(card).toHaveTextContent('Page 9 unavailable');
  });

  test('does not link pages of a missing or unready file', async () => {
    await openSources([{ ...threePageFile(), status: 'processing' }], retrieval([citation({ pages: [1] })]));
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(screen.getByRole('article')).toHaveTextContent('Page 1 unavailable');
  });

  test('reports an unusable page target when every cited page is invalid', async () => {
    await openSources([threePageFile()], retrieval([citation({ pages: [0, -1] })]));
    expect(screen.getByRole('article')).toHaveTextContent('Page target unavailable');
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  test('announces a retrieval warning even without citations', () => {
    render(
      <MessageSources
        topic="topic-a"
        files={[]}
        retrieval={retrieval([], { mode: 'none', warning: 'No indexed documents were selected.' })}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('No indexed documents were selected.');
    expect(screen.getByRole('button', { name: /Sources \(0\)/ })).toBeInTheDocument();
  });
});
