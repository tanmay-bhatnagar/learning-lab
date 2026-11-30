import { expect, test } from 'vitest';
import type { LabAsset, LabFile } from '../src/api/types';
import {
  chunkDisplayText,
  formatRank,
  formatTraceScore,
  headingsLabel,
  indexedSelectedIds,
  isIndexedFile,
  modeLabel,
  pagesLabel,
  resolveAssetId,
  traceRequest,
} from '../src/retrievalTraceHelpers';
import { assetApiUrl } from '../src/api/urls';

const indexed: LabFile = { id: 'a', name: 'paper.pdf', status: 'ready', parser: 'docling', index_status: 'ready' };
const legacy: LabFile = { id: 'b', name: 'notes.pdf', status: 'ready', parser: 'markitdown', index_status: undefined };
const assets: LabAsset[] = [{ id: 'fig-1', name: 'paper.figure-1.png', kind: 'figure', page: 2 }];

test('indexed selection keeps only ready indexed files and dedupes trace requests', () => {
  expect(isIndexedFile(indexed)).toBe(true);
  expect(isIndexedFile(legacy)).toBe(false);
  expect(indexedSelectedIds([indexed, legacy], ['a', 'b', 'a'])).toEqual(['a']);
  expect(traceRequest('  calibration  ', ['a', 'a'], 6)).toEqual({ query: 'calibration', file_ids: ['a'], top_k: 6 });
});

test('asset refs resolve stored names to API asset ids and build file-scoped URLs', () => {
  const file = { ...indexed, assets };
  expect(resolveAssetId(file, 'fig-1')).toBe('fig-1');
  expect(resolveAssetId(file, 'paper.figure-1.png')).toBe('fig-1');
  expect(resolveAssetId(file, 'missing.png')).toBeNull();
  expect(assetApiUrl('topic-1', 'a', 'fig-1')).toBe('/api/topics/topic-1/files/a/assets/fig-1');
});

test('trace formatting exposes ranks, BM25, cosine, and mode labels', () => {
  expect(formatRank(null)).toBe('—');
  expect(formatRank(2)).toBe('#2');
  expect(formatTraceScore({ rank: 1, score: -3.456 }, 'keyword')).toBe('-3.456');
  expect(formatTraceScore({ rank: 1, score: 0.8123, cosine: 0.8123 }, 'embedding')).toBe('0.8123');
  expect(formatTraceScore({ rank: 1, score: 0.016393 }, 'fusion')).toBe('0.01639');
  expect(modeLabel('hybrid')).toBe('Hybrid (keyword + embeddings + RRF)');
  expect(chunkDisplayText({ contextualized_text: 'Heading\nBody' })).toBe('Heading\nBody');
});

test('page and heading labels cover missing, single and multiple values', () => {
  expect([null, undefined, []].map((pages) => pagesLabel(pages))).toEqual(['No page', 'No page', 'No page']);
  expect(pagesLabel([3])).toBe('Page 3');
  expect(pagesLabel([3, 4])).toBe('Pages 3, 4');
  expect([null, undefined, []].map((headings) => headingsLabel(headings))).toEqual([
    'No heading',
    'No heading',
    'No heading',
  ]);
  expect(headingsLabel(['Results', 'Accuracy'])).toBe('Results › Accuracy');
});
