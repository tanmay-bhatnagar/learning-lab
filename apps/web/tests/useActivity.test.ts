import { describe, expect, test } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useActivity } from '../src/hooks/useActivity';

describe('useActivity', () => {
  test('begin and end drive a single activity owner', () => {
    const { result } = renderHook(() => useActivity());
    expect(result.current.activity).toBe('idle');

    let started = false;
    act(() => {
      started = result.current.begin('send');
    });
    expect(started).toBe(true);
    expect(result.current.activity).toBe('sending');

    act(() => {
      expect(result.current.begin('upload')).toBe(false);
    });

    act(() => {
      result.current.end();
    });
    expect(result.current.activity).toBe('idle');
  });

  test('mirror ref blocks same-tick re-entry before render', () => {
    const { result } = renderHook(() => useActivity());
    act(() => {
      expect(result.current.begin('upload')).toBe(true);
      expect(result.current.begin('upload')).toBe(false);
      result.current.end();
    });
  });

  test('begin and end keep their identities across renders', () => {
    const { result } = renderHook(() => useActivity());
    const { begin, end } = result.current;

    act(() => {
      begin('saveSettings');
    });
    act(() => end());

    expect(result.current.begin).toBe(begin);
    expect(result.current.end).toBe(end);
  });

  test('a refused begin keeps the current owner, and a repeated end is harmless', () => {
    const { result } = renderHook(() => useActivity());
    act(() => {
      result.current.begin('buildMap');
    });

    act(() => {
      expect(result.current.begin('send')).toBe(false);
    });
    expect(result.current.activity).toBe('buildingMap');

    act(() => {
      result.current.end();
      result.current.end();
    });
    expect(result.current.activity).toBe('idle');
    act(() => {
      expect(result.current.begin('send')).toBe(true);
    });
    expect(result.current.activity).toBe('sending');
  });
});
