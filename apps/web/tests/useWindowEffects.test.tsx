import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';
import { useSidebarDefault, useTopicSidebarClose, useWindowDragGuards } from '../src/hooks/useWindowEffects';

const originalWidth = window.innerWidth;

function setWidth(width: number) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width, writable: true });
}

function dragEvent(type: string, types: string[]) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  const dataTransfer = { types, dropEffect: 'copy' };
  Object.defineProperty(event, 'dataTransfer', { value: dataTransfer });
  return { event, dataTransfer };
}

afterEach(() => setWidth(originalWidth));

describe('useSidebarDefault', () => {
  test.each([
    [1024, true],
    [701, true],
    [700, false],
    [375, false],
  ])('opens the sidebar by default at width %i: %s', (width, open) => {
    setWidth(width);
    const { result } = renderHook(() => useSidebarDefault());
    expect(result.current.sidebar).toBe(open);
    act(() => result.current.setSidebar(!open));
    expect(result.current.sidebar).toBe(!open);
  });
});

describe('useTopicSidebarClose', () => {
  test.each([
    [700, [[false]]],
    [1024, []],
  ])('at width %i closes the sidebar only on narrow screens', (width, calls) => {
    setWidth(width);
    const setSidebar = vi.fn();
    const { result } = renderHook(() => useTopicSidebarClose(setSidebar));
    result.current();
    expect(setSidebar.mock.calls).toEqual(calls);
  });
});

describe('useWindowDragGuards', () => {
  test('prevents the browser from navigating to a file dragged outside the drop zone', () => {
    const setDragging = vi.fn();
    const depth = { current: 0 };
    renderHook(() => useWindowDragGuards(setDragging, depth));

    const files = dragEvent('dragover', ['Files']);
    window.dispatchEvent(files.event);
    expect(files.event.defaultPrevented).toBe(true);
    expect(files.dataTransfer.dropEffect).toBe('none');

    const text = dragEvent('dragover', ['text/plain']);
    window.dispatchEvent(text.event);
    expect(text.event.defaultPrevented).toBe(false);
    expect(text.dataTransfer.dropEffect).toBe('copy');
    expect(setDragging).not.toHaveBeenCalled();
  });

  test.each(['drop', 'dragend'])('a window %s resets the drag highlight and nesting depth', (type) => {
    const setDragging = vi.fn();
    const depth = { current: 3 };
    renderHook(() => useWindowDragGuards(setDragging, depth));

    const { event } = dragEvent(type, ['Files']);
    window.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(true);
    expect(setDragging).toHaveBeenCalledWith(false);
    expect(depth.current).toBe(0);
  });

  test('removes every window listener on unmount', () => {
    const add = vi.spyOn(window, 'addEventListener');
    const remove = vi.spyOn(window, 'removeEventListener');
    const setDragging = vi.fn();
    const depth = { current: 2 };
    const { unmount } = renderHook(() => useWindowDragGuards(setDragging, depth));
    const added = add.mock.calls.filter(([type]) => ['dragover', 'drop', 'dragend'].includes(String(type)));
    expect(added.map(([type]) => type)).toEqual(['dragover', 'drop', 'dragend']);

    unmount();

    for (const [type, listener] of added) expect(remove).toHaveBeenCalledWith(type, listener);
    const { event } = dragEvent('drop', ['Files']);
    window.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
    expect(setDragging).not.toHaveBeenCalled();
    expect(depth.current).toBe(2);
  });
});
