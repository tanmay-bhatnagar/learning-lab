import { expect, test } from 'vitest';
import type { Citation, MessageRetrieval } from '../src/api/types';
import {
  citationChunkLabel,
  hasSources,
  modeBadgeLabel,
  sourcesButtonLabel,
  sourcesCount,
} from '../src/citationsHelpers';
import { originalPdfUrl } from '../src/api/urls';

const citation = (chunk_id: string): Citation => ({
  chunk_id,
  file_id: 'f1',
  file_name: 'paper.pdf',
  headings: [],
  pages: [],
  bboxes: [],
  assets: [],
});

test('sources helpers count citations and build button labels', () => {
  const retrieval: MessageRetrieval = { mode: 'keyword', citations: [citation('a'), citation('b')] };
  expect(sourcesCount(undefined)).toBe(0);
  expect(sourcesCount(retrieval)).toBe(2);
  expect(hasSources(retrieval)).toBe(true);
  expect(hasSources({ mode: 'none', citations: [] })).toBe(false);
  expect(hasSources({ mode: 'fallback', citations: [], warning: 'No matches were available.' })).toBe(true);
  expect(sourcesButtonLabel(3)).toBe('Sources (3)');
});

test('citation labels expose mode badges and chunk numbers', () => {
  expect(modeBadgeLabel('hybrid')).toBe('Hybrid (keyword + embeddings + RRF)');
  expect(modeBadgeLabel('none')).toBe('No retrieval');
  expect(citationChunkLabel(0)).toBe('Chunk 1');
  expect(citationChunkLabel(undefined)).toBeNull();
});

test('citation PDF links use the topic-scoped API route and page fragment', () => {
  expect(originalPdfUrl('quantum', 'paper1', 3)).toBe('/api/topics/quantum/files/paper1/original#page=3');
});
