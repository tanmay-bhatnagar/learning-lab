import { describe, expect, test, vi, afterEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { useThinkingPrefs } from '../src/hooks/useThinkingPrefs';

describe('useThinkingPrefs', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  test('reports localStorage write failures', async () => {
    const original = window.localStorage.setItem.bind(window.localStorage);
    vi.spyOn(window.localStorage, 'setItem').mockImplementation((key, value) => {
      if (key === 'lab-thinking') throw new Error('quota');
      original(key, value);
    });
    const { result } = renderHook(() => useThinkingPrefs());
    expect(result.current.storageError).toMatch(/Thinking preferences could not be saved/i);
    act(() => result.current.setThink(true, 'model-a'));
    await waitFor(() => expect(result.current.storageError).toMatch(/Thinking preferences could not be saved/i));
  });

  test('reads valid saved preferences', () => {
    localStorage.setItem('lab-thinking', JSON.stringify({ 'model-a': true, 'model-b': 'high' }));

    const { result } = renderHook(() => useThinkingPrefs());

    expect(result.current.thinking).toEqual({ 'model-a': true, 'model-b': 'high' });
    expect(result.current.storageError).toBe('');
  });

  test.each([
    ['corrupt JSON', '{not json'],
    ['an array', '[true]'],
    ['a non-boolean, non-string value', JSON.stringify({ 'model-a': 3 })],
  ])('ignores %s in storage', (_name, raw) => {
    localStorage.setItem('lab-thinking', raw);

    const { result } = renderHook(() => useThinkingPrefs());

    expect(result.current.thinking).toEqual({});
    expect(result.current.storageError).toBe('');
  });

  test('persists a choice per model and keeps the others', async () => {
    localStorage.setItem('lab-thinking', JSON.stringify({ 'model-a': true }));
    const { result } = renderHook(() => useThinkingPrefs());

    act(() => result.current.setThink('low', 'model-b'));

    expect(result.current.thinking).toEqual({ 'model-a': true, 'model-b': 'low' });
    await waitFor(() =>
      expect(JSON.parse(localStorage.getItem('lab-thinking') ?? '{}')).toEqual({ 'model-a': true, 'model-b': 'low' }),
    );
    expect(result.current.storageError).toBe('');
  });
});
