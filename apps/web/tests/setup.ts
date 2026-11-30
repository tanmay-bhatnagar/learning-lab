import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, beforeEach, vi } from 'vitest';

// Testing Library only sets this when Vitest globals are enabled; without it React never reports
// state updates that escape act(), so the console guard below could not catch them.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const consoleProblems: string[] = [];
for (const level of ['error', 'warn'] as const) {
  console[level] = (...args: unknown[]) => {
    consoleProblems.push(`console.${level}: ${args.map(String).join(' ')}`);
  };
}

function storage(): Storage {
  const map = new Map<string, string>();
  return {
    get length() {
      return map.size;
    },
    clear: () => map.clear(),
    getItem: (key) => map.get(key) ?? null,
    key: (index) => [...map.keys()][index] ?? null,
    removeItem: (key) => {
      map.delete(key);
    },
    setItem: (key, value) => {
      map.set(key, value);
    },
  };
}

if (typeof DataTransfer === 'undefined') {
  class DataTransferPolyfill {
    private readonly filesList: File[] = [];
    items = {
      add: (file: File) => {
        this.filesList.push(file);
      },
    };
    get files(): FileList {
      const list = {
        length: this.filesList.length,
        item: (index: number) => this.filesList[index] ?? null,
      } as FileList;
      this.filesList.forEach((file, index) => {
        Object.defineProperty(list, index, { value: file });
      });
      return list;
    }
  }
  Object.defineProperty(globalThis, 'DataTransfer', { value: DataTransferPolyfill, writable: true });
}

beforeEach(() => {
  Object.defineProperty(window, 'localStorage', { configurable: true, value: storage(), writable: true });
  Element.prototype.scrollIntoView = () => {};
});

afterEach(() => {
  cleanup();
  const fakeTimersLeaked = vi.isFakeTimers();
  if (fakeTimersLeaked) vi.useRealTimers();
  const problems = consoleProblems.splice(0);
  if (fakeTimersLeaked) problems.push('fake timers were left installed; call vi.useRealTimers() in the test');
  if (problems.length) {
    throw new Error(`Tests must not log React or runtime warnings:\n${problems.join('\n')}`);
  }
});
