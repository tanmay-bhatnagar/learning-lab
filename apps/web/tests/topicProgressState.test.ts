import { describe, expect, test } from 'vitest';
import {
  defaultTopicProgressMessageRange,
  emptyTopicProgressEditor,
  topicProgressEditorReducer,
  topicProgressIsDirty,
} from '../src/state/topicProgress';
import type { TopicProgress, TopicProgressDraft } from '../src/api/topicProgress';

const saved = (revision: number, progress: string): TopicProgress => ({
  version: 1,
  revision,
  updated_at: revision === 0 ? null : '2026-10-20T12:30:00Z',
  progress,
});

describe('topic progress editor state', () => {
  test('defaults to the latest contiguous complete message range after an interrupted turn', () => {
    const messages = [
      { role: 'user', content: 'First complete question' },
      { role: 'assistant', content: 'First complete answer' },
      { role: 'user', content: 'Interrupted question' },
      { role: 'assistant', content: 'Partial answer', incomplete: true },
      { role: 'user', content: 'Later complete question' },
      { role: 'assistant', content: 'Later complete answer' },
    ];

    expect(defaultTopicProgressMessageRange(messages)).toEqual({ startIndex: 4, endIndex: 6 });
  });

  test('a loaded server record becomes the editable baseline', () => {
    const editor = topicProgressEditorReducer(emptyTopicProgressEditor('topic-a'), {
      type: 'loaded',
      record: saved(3, 'Saved note'),
    });

    expect(editor).toMatchObject({ record: saved(3, 'Saved note'), candidate: 'Saved note', baseRevision: 3 });
    expect(topicProgressIsDirty(editor)).toBe(false);
  });

  test('refresh never replaces an unsaved candidate without explicit discard', () => {
    const loaded = topicProgressEditorReducer(emptyTopicProgressEditor('topic-a'), {
      type: 'loaded',
      record: saved(3, 'Saved note'),
    });
    const edited = topicProgressEditorReducer(loaded, { type: 'edited', candidate: 'My unsaved correction' });
    const blocked = topicProgressEditorReducer(edited, {
      type: 'refreshed',
      record: saved(4, 'Other conversation update'),
      discardCandidate: false,
    });

    expect(blocked.candidate).toBe('My unsaved correction');
    expect(blocked.record).toEqual(saved(3, 'Saved note'));
    expect(blocked.error).toMatch(/unsaved/i);

    const discarded = topicProgressEditorReducer(edited, {
      type: 'refreshed',
      record: saved(4, 'Other conversation update'),
      discardCandidate: true,
    });
    expect(discarded).toMatchObject({
      record: saved(4, 'Other conversation update'),
      candidate: 'Other conversation update',
    });
  });

  test('draft uses its captured revision after a concurrent refresh and applies only if editor was untouched', () => {
    const initial = topicProgressEditorReducer(emptyTopicProgressEditor('topic-a'), {
      type: 'loaded',
      record: saved(3, 'Saved note'),
    });
    const refreshed = topicProgressEditorReducer(initial, {
      type: 'refreshed',
      record: saved(4, 'Concurrent saved note'),
      discardCandidate: false,
    });
    const draft: TopicProgressDraft = {
      revision: 3,
      progress: 'Candidate from selected messages',
      start_index: 2,
      end_index: 5,
    };
    const applied = topicProgressEditorReducer(refreshed, {
      type: 'drafted',
      draft,
      conversationId: 'default',
      expectedEditRevision: refreshed.editRevision,
    });

    expect(applied.record).toEqual(saved(4, 'Concurrent saved note'));
    expect(applied.candidate).toBe(draft.progress);
    expect(applied.baseRevision).toBe(3);
    expect(applied.sourceRange).toEqual({ conversationId: 'default', startIndex: 2, endIndex: 5 });
    expect(topicProgressIsDirty(applied)).toBe(true);
  });

  test('a completed draft does not overwrite edits made while it was running', () => {
    const loaded = topicProgressEditorReducer(emptyTopicProgressEditor('topic-a'), {
      type: 'loaded',
      record: saved(3, 'Saved note'),
    });
    const requestEditRevision = loaded.editRevision;
    const changedWhileGenerating = topicProgressEditorReducer(loaded, {
      type: 'edited',
      candidate: 'New manual edit during generation',
    });
    const ignoredDraft = topicProgressEditorReducer(changedWhileGenerating, {
      type: 'drafted',
      draft: { revision: 3, progress: 'Generated candidate', start_index: 0, end_index: 2 },
      conversationId: 'default',
      expectedEditRevision: requestEditRevision,
    });

    expect(ignoredDraft.candidate).toBe('New manual edit during generation');
    expect(ignoredDraft.error).toMatch(/changed while the draft/i);
  });

  test('a failed save retains the candidate and the revision it was based on', () => {
    const loaded = topicProgressEditorReducer(emptyTopicProgressEditor('topic-a'), {
      type: 'loaded',
      record: saved(3, 'Saved note'),
    });
    const edited = topicProgressEditorReducer(loaded, { type: 'edited', candidate: 'Keep this candidate' });
    const failed = topicProgressEditorReducer(edited, { type: 'failed', message: 'revision conflict' });

    expect(failed.candidate).toBe('Keep this candidate');
    expect(failed.baseRevision).toBe(3);
    expect(failed.error).toBe('revision conflict');
  });

  test('a save response adopts the new baseline without discarding edits made while saving', () => {
    const loaded = topicProgressEditorReducer(emptyTopicProgressEditor('topic-a'), {
      type: 'loaded',
      record: saved(3, 'Saved note'),
    });
    const submitted = topicProgressEditorReducer(loaded, { type: 'edited', candidate: 'Submitted note' });
    const editedAgain = topicProgressEditorReducer(submitted, { type: 'edited', candidate: 'Newer unsaved edit' });
    const savedResponse = topicProgressEditorReducer(editedAgain, {
      type: 'saved',
      record: saved(4, 'Submitted note'),
      expectedEditRevision: submitted.editRevision,
    });

    expect(savedResponse.record).toEqual(saved(4, 'Submitted note'));
    expect(savedResponse.candidate).toBe('Newer unsaved edit');
    expect(savedResponse.baseRevision).toBe(4);
    expect(topicProgressIsDirty(savedResponse)).toBe(true);
  });

  const selection = {
    path_id: '11111111-1111-4111-8111-111111111111',
    session_revision: 'a'.repeat(64),
    message_ids: ['22222222-2222-4222-8222-222222222222', '33333333-3333-4333-8333-333333333333'],
  };
  const drafted = (editor: ReturnType<typeof emptyTopicProgressEditor>) =>
    topicProgressEditorReducer(editor, {
      type: 'drafted',
      draft: { revision: 3, progress: 'Generated candidate', start_index: 2, end_index: 4, ...selection },
      conversationId: 'default',
      expectedEditRevision: editor.editRevision,
    });
  const loaded = () =>
    topicProgressEditorReducer(emptyTopicProgressEditor('topic-a'), { type: 'loaded', record: saved(3, 'Saved note') });

  test('a draft records the exact path, revision and message ids it was generated from', () => {
    expect(drafted(loaded()).sourceRange).toEqual({
      conversationId: 'default',
      startIndex: 2,
      endIndex: 4,
      pathId: selection.path_id,
      sessionRevision: selection.session_revision,
      messageIds: selection.message_ids,
    });
  });

  test('a manual edit detaches the draft source and clears the previous error', () => {
    const failed = topicProgressEditorReducer(drafted(loaded()), { type: 'failed', message: 'revision conflict' });
    expect(topicProgressEditorReducer(failed, { type: 'edited', candidate: 'Hand-written' })).toMatchObject({
      candidate: 'Hand-written',
      sourceRange: null,
      error: '',
    });
  });

  test('a later load never replaces unsaved changes, and a clean load drops any draft source', () => {
    const dirty = drafted(loaded());
    const blocked = topicProgressEditorReducer(dirty, { type: 'loaded', record: saved(5, 'Server note') });
    expect(blocked).toEqual({
      ...dirty,
      error: 'Unsaved progress changes are still here. Save or discard them before loading saved progress.',
    });
    const clean = { ...dirty, candidate: dirty.record?.progress ?? '' };
    expect(topicProgressEditorReducer(clean, { type: 'loaded', record: saved(5, 'Server note') })).toMatchObject({
      record: saved(5, 'Server note'),
      candidate: 'Server note',
      baseRevision: 5,
      sourceRange: null,
      error: '',
    });
  });

  test('a save response keeps the draft source of edits made while saving and clears it otherwise', () => {
    const generated = drafted(loaded());
    const savedNow = topicProgressEditorReducer(generated, {
      type: 'saved',
      record: saved(4, 'Generated candidate'),
      expectedEditRevision: generated.editRevision,
    });
    expect(savedNow.sourceRange).toBeNull();
    const submitted = topicProgressEditorReducer(loaded(), { type: 'edited', candidate: 'Submitted' });
    const regenerated = drafted(submitted);
    const savedLater = topicProgressEditorReducer(regenerated, {
      type: 'saved',
      record: saved(4, 'Submitted'),
      expectedEditRevision: submitted.editRevision,
    });
    expect(savedLater.sourceRange).toEqual(regenerated.sourceRange);
    expect(savedLater.candidate).toBe('Generated candidate');
  });

  test('clearing the error changes nothing else', () => {
    const failed = topicProgressEditorReducer(loaded(), { type: 'failed', message: 'revision conflict' });
    expect(topicProgressEditorReducer(failed, { type: 'clearedError' })).toEqual({ ...failed, error: '' });
  });
});
