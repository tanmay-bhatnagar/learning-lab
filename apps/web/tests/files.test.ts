import { describe, expect, test } from 'vitest';
import { diagnosticLabel, fileMeta, isSelectable, showLegacyUnassessedWarning } from '../src/domain/files';

describe('files domain', () => {
  test('isSelectable rejects processing and error records', () => {
    expect(isSelectable({ id: '1', name: 'a.pdf', status: 'ready', parser: 'docling' })).toBe(true);
    expect(isSelectable({ id: '1', name: 'a.pdf', status: 'processing', parser: 'docling' })).toBe(false);
    expect(isSelectable({ id: '1', name: 'a.pdf', status: 'ready', parser: 'docling', error: 'bad' })).toBe(false);
  });

  test('fileMeta joins parser, status and counts', () => {
    expect(
      fileMeta({
        id: '1',
        name: 'a.pdf',
        status: 'ready',
        parser: 'docling',
        index_mode: 'hybrid',
        page_count: 2,
        asset_count: 1,
      }),
    ).toBe('docling · ready · hybrid index · 2 pages · 1 visual');
  });

  test('fileMeta uses singular counts and omits counts the record does not carry', () => {
    const base = { id: '1', name: 'a.pdf', status: 'ready', parser: 'markitdown' };
    expect(fileMeta(base)).toBe('markitdown · ready');
    expect(fileMeta({ ...base, page_count: 1, asset_count: 0 })).toBe('markitdown · ready · 1 page · 0 visuals');
  });

  test('diagnosticLabel names every backend status and treats legacy ready files as unassessed', () => {
    const base = { id: '1', name: 'a.pdf', status: 'ready', parser: 'docling' };
    const labels = (['confirmed_failure', 'suspected_limitation', 'unassessed'] as const).map((status) =>
      diagnosticLabel({ ...base, extraction_diagnostics: { status, note: '', findings: [] } }),
    );
    expect(labels).toEqual(['confirmed failure', 'suspected limitation', 'unassessed']);
    expect(diagnosticLabel(base)).toBe('unassessed');
    expect(diagnosticLabel({ ...base, status: 'processing' })).toBeNull();
  });

  test('showLegacyUnassessedWarning flags ready files without diagnostics', () => {
    expect(showLegacyUnassessedWarning({ id: '1', name: 'a.pdf', status: 'ready', parser: 'docling' })).toBe(true);
    expect(
      showLegacyUnassessedWarning({
        id: '1',
        name: 'a.pdf',
        status: 'ready',
        parser: 'docling',
        extraction_diagnostics: { status: 'unassessed', note: '', findings: [] },
      }),
    ).toBe(false);
  });
});
