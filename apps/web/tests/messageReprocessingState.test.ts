import { describe, expect, test } from 'vitest';
import { messagesWithVersionsSchema } from '../src/api/messageReprocessing';
import { messageSchema, streamEventSchema, type Message } from '../src/api/types';
import { candidatePreview, isReprocessableQuestion, type MessageVersioning } from '../src/state/messageReprocessing';
import capture from './fixtures/backendCapture.json';

function versioned(key: 'messages.versions.afterImport' | 'messages.versions.afterReprocess') {
  const body = messagesWithVersionsSchema.parse(capture[key].body);
  const { session_revision, active_path_id, paths, versions } = body;
  if (!session_revision || !active_path_id || !paths || !versions) throw new Error(`${key} is not versioned.`);
  const versioning: NonNullable<MessageVersioning> = { session_revision, active_path_id, paths, versions };
  return { messages: body.messages, versioning };
}

describe('message reprocessing state', () => {
  test('only ordinary user questions on the active path can be reprocessed', () => {
    const { messages, versioning } = versioned('messages.versions.afterImport');
    const [question, answer, prerequisiteImport] = messages;
    expect(prerequisiteImport.prerequisite_import).toBeTruthy();
    expect(messages.map((message) => isReprocessableQuestion(message, versioning))).toEqual([true, false, false]);

    const summaryImport = messageSchema.parse(capture.summaryImport.body.message);
    expect(summaryImport.summary_import).toBeTruthy();
    expect(isReprocessableQuestion({ ...summaryImport, id: question.id }, versioning)).toBe(false);
    expect(isReprocessableQuestion(answer, versioning)).toBe(false);
  });

  test('a question from an inactive path, an unknown active path, missing id or unversioned history is not reprocessable', () => {
    const afterImport = versioned('messages.versions.afterImport');
    const afterReprocess = versioned('messages.versions.afterReprocess');
    const original = afterImport.messages[0];
    const candidate = afterReprocess.messages[0];

    expect(isReprocessableQuestion(candidate, afterReprocess.versioning)).toBe(true);
    expect(isReprocessableQuestion(original, afterReprocess.versioning)).toBe(false);
    expect(
      isReprocessableQuestion(original, {
        ...afterImport.versioning,
        active_path_id: '00000000-0000-4000-8000-000000000000',
      }),
    ).toBe(false);
    const withoutId: Message = { role: 'user', content: original.content };
    expect(isReprocessableQuestion(withoutId, afterImport.versioning)).toBe(false);
    expect(isReprocessableQuestion(original, null)).toBe(false);
  });

  test('candidate preview folds the captured reprocess stream into answer text and thinking', () => {
    const events = capture['reprocess.stream'].body.map((event) => streamEventSchema.parse(event));
    const text = (type: 'token' | 'thinking') =>
      events.flatMap((event) => (event.type === type && event.text ? [event.text] : [])).join('');
    expect(text('token')).not.toBe('');
    expect(candidatePreview(events)).toEqual({ content: text('token'), thinking: text('thinking') });
    expect(candidatePreview([])).toEqual({ content: '', thinking: '' });
  });
});
