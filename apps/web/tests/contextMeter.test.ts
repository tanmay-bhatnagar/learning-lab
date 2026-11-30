import { describe, expect, test } from 'vitest';
import { contextMeter } from '../src/domain/contextMeter';

const settings = { model: 'm', context_limit: 2000, parser: 'docling', embedding_model: 'e', retrieval_top_k: 6 };

describe('contextMeter', () => {
  test('computes percent and labels from context and settings', () => {
    expect(contextMeter({}, { ...settings, context_limit: 1000 }).used).toBeUndefined();
    const filled = contextMeter({ used: 250, limit: 1000, estimated: true }, settings);
    expect(filled.percent).toBe(25);
    expect(filled.limit).toBe(1000);
    expect(filled.label).toBe('~250 / 1,000');
  });

  test('before any turn it shows a neutral label against the configured limit', () => {
    for (const context of [{}, { used: null, limit: null, estimated: null }]) {
      expect(contextMeter(context, settings)).toEqual({
        limit: 2000,
        used: undefined,
        estimated: undefined,
        percent: 0,
        label: 'Context tokens',
      });
    }
  });

  test('exact counts have no estimate marker, and zero usage is still a count', () => {
    expect(contextMeter({ used: 1500, limit: 3000, estimated: false }, settings).label).toBe('1,500 / 3,000');
    expect(contextMeter({ used: 0 }, settings)).toMatchObject({ used: 0, percent: 0, label: '0 / 2,000' });
  });

  test('a missing or zero context limit falls back to settings, and overflow is clamped', () => {
    expect(contextMeter({ used: 500, limit: 0 }, settings)).toMatchObject({ limit: 2000, percent: 25 });
    expect(contextMeter({ used: 5000, limit: 4000 }, settings)).toMatchObject({
      percent: 100,
      label: '5,000 / 4,000',
    });
  });
});
