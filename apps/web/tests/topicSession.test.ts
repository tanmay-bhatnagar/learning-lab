import { describe, expect, test } from 'vitest';
import {
  filesRefreshed,
  conversationRequested,
  goalSaved,
  inputChanged,
  topicLoaded,
  topicRequested,
  topicSessionReducer,
} from '../src/state/topicSession';

describe('topicSession', () => {
  test('topicRequested clears session fields and marks loading', () => {
    const next = topicRequested();
    expect(next.messages).toEqual([]);
    expect(next.topicLoading).toBe(true);
    expect(next.input).toBe('');
  });

  test('topicLoaded preserves in-flight input across load completion', () => {
    const loading = { ...topicRequested(), input: '' };
    const withInput = inputChanged(loading, 'typed during load');
    const next = topicLoaded(withInput, {
      messages: [{ role: 'user', content: 'loaded' }],
      context: { used: 2 },
      files: [{ id: 'f', name: 'a.pdf', status: 'ready', parser: 'docling' }],
      topic: { id: 't', name: 'T', learning_goal: 'Learn' },
    });
    expect(next.input).toBe('typed during load');
    expect(next.goalDraft).toBe('Learn');
    expect(next.topicReady).toBe(true);
  });

  test('conversation load preserves an unsaved topic goal draft', () => {
    const current = { ...empty(), learningGoal: 'Saved goal', goalDraft: 'Unsaved goal', topicReady: true };
    const loading = conversationRequested(current);
    const next = topicLoaded(loading, {
      messages: [],
      context: {},
      files: [],
      topic: { id: 't', name: 'T', learning_goal: 'Saved goal' },
    });
    expect(next.goalDraft).toBe('Unsaved goal');
    expect(next.learningGoal).toBe('Saved goal');
    expect(next.topicReady).toBe(true);
  });

  test('filesRefreshed keeps selection only for existing files', () => {
    const next = filesRefreshed({ ...empty(), selected: ['keep', 'drop'], files: [] }, [
      { id: 'keep', name: 'stay.pdf', status: 'ready', parser: 'docling' },
    ]);
    expect(next.selected).toEqual(['keep']);
  });

  test('goalSaved updates draft and notice', () => {
    const next = goalSaved(empty(), 'Saved goal');
    expect(next.learningGoal).toBe('Saved goal');
    expect(next.goalNotice).toMatch(/saved/i);
  });

  test('selectionChanged replaces selected ids', () => {
    const next = topicSessionReducer(
      { ...empty(), selected: ['a'] },
      { type: 'selectionChanged', selected: ['a', 'b'] },
    );
    expect(next.selected).toEqual(['a', 'b']);
  });

  test('topic load adopts the saved goal when the draft was clean and restores saved selection and versioning', () => {
    const current = { ...empty(), learningGoal: 'Old goal', goalDraft: 'Old goal', goalNotice: 'Saved.' };
    const next = topicLoaded(current, {
      messages: [],
      context: { used: 3 },
      files: [file('a')],
      selected: ['a'],
      topic: { id: 't', name: 'T', learning_goal: null },
      versioning,
    });
    expect(next).toMatchObject({
      learningGoal: '',
      goalDraft: '',
      goalNotice: '',
      selected: ['a'],
      versioning,
      topicReady: true,
      topicLoading: false,
    });
  });

  test('conversation requests clear the conversation but keep topic files, selection and goal', () => {
    const current = {
      ...empty(),
      messages: [{ role: 'user', content: 'Hi' }],
      versioning,
      context: { used: 5 },
      files: [file('a')],
      selected: ['a'],
      learningGoal: 'Goal',
      goalDraft: 'Goal',
      input: 'draft',
      topicReady: true,
    };
    expect(topicSessionReducer(current, { type: 'conversationRequested' })).toEqual({
      ...current,
      messages: [],
      versioning: null,
      context: {},
      input: '',
      topicReady: false,
      topicLoading: true,
    });
  });

  test('a failed topic load is neither ready nor loading and keeps what was shown', () => {
    const current = { ...topicRequested(), files: [file('a')] };
    expect(topicSessionReducer(current, { type: 'topicFailed' })).toEqual({
      ...current,
      topicReady: false,
      topicLoading: false,
    });
  });

  test('selection toggles add and remove one file id', () => {
    const added = topicSessionReducer(
      { ...empty(), selected: ['a'] },
      { type: 'selectionToggled', fileId: 'b', checked: true },
    );
    expect(added.selected).toEqual(['a', 'b']);
    expect(topicSessionReducer(added, { type: 'selectionToggled', fileId: 'a', checked: false }).selected).toEqual([
      'b',
    ]);
  });

  test('an uploaded file replaces an earlier record with the same id and is appended last', () => {
    const current = { ...empty(), files: [file('a'), file('b')] };
    const updated = { ...file('a'), status: 'error', error: 'Conversion failed.' };
    expect(topicSessionReducer(current, { type: 'fileUploaded', file: updated }).files).toEqual([file('b'), updated]);
  });

  test('messagesChanged accepts a replacement list or an updater of the current messages', () => {
    const current = { ...empty(), messages: [{ role: 'user', content: 'Hi' }] };
    const appended = topicSessionReducer(current, {
      type: 'messagesChanged',
      value: (messages) => [...messages, { role: 'assistant', content: 'Hello' }],
    });
    expect(appended.messages.map((message) => message.content)).toEqual(['Hi', 'Hello']);
    expect(topicSessionReducer(appended, { type: 'messagesChanged', value: [] }).messages).toEqual([]);
  });

  test('context changes and canonical history replacement update only conversation fields', () => {
    const current = { ...empty(), files: [file('a')], selected: ['a'], input: 'draft', versioning };
    const withContext = topicSessionReducer(current, { type: 'contextChanged', context: { used: 9, limit: 10 } });
    expect(withContext).toEqual({ ...current, context: { used: 9, limit: 10 } });
    const replaced = topicSessionReducer(withContext, {
      type: 'conversationHistoryReplaced',
      messages: [{ role: 'user', content: 'Saved' }],
      context: {},
    });
    expect(replaced).toEqual({
      ...current,
      messages: [{ role: 'user', content: 'Saved' }],
      context: {},
      versioning: null,
    });
  });

  test('every action leaves the previous state untouched', () => {
    const current = deepFreeze({
      ...empty(),
      messages: [{ role: 'user', content: 'Hi' }],
      files: [file('a')],
      selected: ['a'],
      versioning,
    });
    const actions: Parameters<typeof topicSessionReducer>[1][] = [
      { type: 'topicRequested' },
      { type: 'conversationRequested' },
      {
        type: 'topicLoaded',
        payload: { messages: [], context: {}, files: [], topic: { id: 't', name: 'T' } },
      },
      { type: 'topicFailed' },
      { type: 'inputChanged', value: 'x' },
      { type: 'goalDraftChanged', value: 'x' },
      { type: 'selectionToggled', fileId: 'b', checked: true },
      { type: 'selectionToggled', fileId: 'a', checked: false },
      { type: 'selectionChanged', selected: [] },
      { type: 'filesRefreshed', files: [] },
      { type: 'goalSaved', learningGoal: 'x' },
      { type: 'fileUploaded', file: file('c') },
      { type: 'messagesChanged', value: (messages) => [...messages, { role: 'assistant', content: '' }] },
      { type: 'contextChanged', context: { used: 1 } },
      { type: 'conversationHistoryReplaced', messages: [], context: {} },
    ];
    for (const action of actions) expect(() => topicSessionReducer(current, action)).not.toThrow();
  });
});

const versioning = {
  session_revision: 'a'.repeat(64),
  active_path_id: '11111111-1111-4111-8111-111111111111',
  paths: [{ id: '11111111-1111-4111-8111-111111111111', message_ids: [] }],
  versions: [],
};

function file(id: string) {
  return { id, name: `${id}.pdf`, status: 'ready', parser: 'docling' };
}

function deepFreeze<T>(value: T): T {
  if (value && typeof value === 'object') {
    Object.values(value).forEach(deepFreeze);
    Object.freeze(value);
  }
  return value;
}

function empty() {
  return {
    messages: [],
    versioning: null,
    files: [],
    selected: [],
    context: {},
    learningGoal: '',
    goalDraft: '',
    goalNotice: '',
    topicReady: false,
    topicLoading: false,
    input: '',
  };
}
