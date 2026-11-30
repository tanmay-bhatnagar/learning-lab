import { describe, expect, test } from 'vitest';
import { documentMapResponseSchema, type MapSection } from '../src/api/documentMap';
import { filesResponseSchema } from '../src/api/types';
import { findMapSection, mapSectionUnits, mapUnavailableReason } from '../src/state/documentMap';
import capture from './fixtures/backendCapture.json';

function readyMap() {
  const response = documentMapResponseSchema.parse(capture['map.ready'].body);
  if (response.status !== 'ready') throw new Error('Expected a ready map capture.');
  return response.map;
}

describe('document map state helpers', () => {
  test('a captured Docling file can be mapped; unready or non-Docling records explain why not', () => {
    const [file] = filesResponseSchema.parse(capture['files.list'].body).files;
    expect(mapUnavailableReason(file)).toBeNull();
    expect(mapUnavailableReason({ ...file, status: 'processing' })).toBe('not ready');
    expect(mapUnavailableReason({ ...file, status: 'error' })).toBe('not ready');
    expect(mapUnavailableReason({ ...file, parser: 'pypdf' })).toBe('requires a Docling parse');
    expect(mapUnavailableReason({ ...file, docling_name: null })).toBe('requires a Docling parse');
  });

  test('sections are found at any depth and unknown ids return null', () => {
    const map = readyMap();
    const [methods, results] = map.sections;
    const nestedChild: MapSection = { ...results, id: 'section-nested', children: [] };
    const tree: MapSection[] = [{ ...methods, children: [{ ...results, children: [nestedChild] }] }];

    expect(findMapSection(map.sections, results.id)?.title).toBe('Results');
    expect(findMapSection(tree, 'section-nested')).toBe(nestedChild);
    expect(findMapSection(tree, 'section-missing')).toBeNull();
    expect(findMapSection([], methods.id)).toBeNull();
  });

  test('section units follow the section order and skip ids missing from the map', () => {
    const map = readyMap();
    const [methods] = map.sections;
    expect(mapSectionUnits(methods, map.units).map((unit) => unit.id)).toEqual(methods.source_unit_ids);

    const reordered = { ...methods, source_unit_ids: [...methods.source_unit_ids].reverse().concat('unit-missing') };
    expect(mapSectionUnits(reordered, map.units).map((unit) => unit.id)).toEqual(
      [...methods.source_unit_ids].reverse(),
    );
    expect(mapSectionUnits(methods, [])).toEqual([]);
  });
});
