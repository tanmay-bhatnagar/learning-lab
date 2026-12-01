import { describe, expect, test, vi } from 'vitest';
import type { z } from 'zod';
import { api, stream } from '../src/api/client';
import {
  documentMapResponseSchema,
  mapSectionResponseSchema,
  streamDocumentSummary,
  summaryImportResponseSchema,
  summaryStreamEventSchema,
} from '../src/api/documentMap';
import { learnerContextSchema, updateLearnerContext } from '../src/api/learnerContext';
import { messagesWithVersionsSchema } from '../src/api/messageReprocessing';
import {
  prerequisiteImportResponseSchema,
  prerequisiteStateSchema,
  prerequisiteStreamEventSchema,
  readSavedPrerequisites,
  streamPrerequisites,
  type PrerequisiteAttempt,
} from '../src/api/prerequisites';
import { cvTextSchema, cvUploadResponseSchema, proficiencySchema, profileSchema } from '../src/api/profile';
import { reprocessChat, alreadyAcceptedReprocessSchema } from '../src/api/reprocess';
import { draftTopicProgress, topicProgressDraftSchema, topicProgressSchema } from '../src/api/topicProgress';
import {
  conversationSchema,
  conversationsResponseSchema,
  fileChunksResponseSchema,
  filesResponseSchema,
  labFileSchema,
  learningGoalResponseSchema,
  markdownResponseSchema,
  messagesResponseSchema,
  modelsResponseSchema,
  retrievalTraceResponseSchema,
  settingsSchema,
  streamEventSchema,
  topicSchema,
  topicsResponseSchema,
  type StreamEvent,
} from '../src/api/types';
import captured from './fixtures/backendCapture.json';

// Payloads produced by the current FastAPI app; regenerate with tests/fixtures/capture_backend_payloads.py.
type Captured = { status: number; body: unknown };
const capture = captured as Record<string, Captured>;
const asserted = new Set<string>();

function entry(name: string): Captured {
  const found = capture[name];
  if (!found) throw new Error(`No captured backend payload named ${name}`);
  asserted.add(name);
  return found;
}

const body = (name: string) => entry(name).body;
const events = <T = Record<string, unknown>>(name: string) => body(name) as T[];

function ndjsonResponse(items: unknown[], contentType = 'application/x-ndjson'): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(controller) {
        for (const item of items) controller.enqueue(encoder.encode(`${JSON.stringify(item)}\n`));
        controller.close();
      },
    }),
    { status: 200, headers: { 'Content-Type': contentType } },
  );
}

function respondWith(name: string) {
  const { status, body: payload } = entry(name);
  const response = Array.isArray(payload)
    ? ndjsonResponse(payload)
    : new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json' } });
  const fetchMock = vi.fn(async () => response);
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

const responseSchemas: Array<[string, z.ZodType]> = [
  ['settings.get', settingsSchema],
  ['settings.put', settingsSchema],
  ['models.ollama', modelsResponseSchema],
  ['models.ollamaUnavailable', modelsResponseSchema],
  ['topics.list', topicsResponseSchema],
  ['topic.create', topicSchema],
  ['topic.get.withoutGoal', topicSchema],
  ['topic.get.withGoal', topicSchema],
  ['topic.goal.put', learningGoalResponseSchema],
  ['files.upload.docling', labFileSchema],
  ['files.upload.parseError', labFileSchema],
  ['files.list', filesResponseSchema],
  ['file.markdown', markdownResponseSchema],
  ['file.chunks', fileChunksResponseSchema],
  ['retrieval.trace', retrievalTraceResponseSchema],
  ['conversation.create', conversationSchema],
  ['conversation.rename', conversationSchema],
  ['conversations.list', conversationsResponseSchema],
  ['messages.empty', messagesWithVersionsSchema],
  ['messages.legacy', messagesResponseSchema],
  ['messages.legacyDefault', messagesResponseSchema],
  ['messages.versions', messagesWithVersionsSchema],
  ['messages.versions.afterReprocess', messagesWithVersionsSchema],
  ['messages.versions.afterImport', messagesWithVersionsSchema],
  ['path.select', messagesWithVersionsSchema],
  ['reprocess.alreadyAccepted', alreadyAcceptedReprocessSchema],
  ['map.notBuilt', documentMapResponseSchema],
  ['map.build', documentMapResponseSchema],
  ['map.ready', documentMapResponseSchema],
  ['map.summarized', documentMapResponseSchema],
  ['map.section.fresh', mapSectionResponseSchema],
  ['map.section.summarized', mapSectionResponseSchema],
  ['summaryImport', summaryImportResponseSchema],
  ['profile.empty', profileSchema],
  ['profile.withCvs', profileSchema],
  ['cv.upload.ready', cvUploadResponseSchema],
  ['cv.upload.parseError', cvUploadResponseSchema],
  ['cv.select', profileSchema],
  ['cv.revoke', profileSchema],
  ['cv.text', cvTextSchema],
  ['proficiency.empty', proficiencySchema],
  ['proficiency.withPending', proficiencySchema],
  ['proficiency.put', proficiencySchema],
  ['proficiency.entry.create', proficiencySchema],
  ['proficiency.entry.update', proficiencySchema],
  ['learnerContext.default', learnerContextSchema],
  ['learnerContext.patch', learnerContextSchema],
  ['prerequisites.current', prerequisiteStateSchema],
  ['prerequisites.saved', prerequisiteStateSchema],
  ['prerequisiteImport', prerequisiteImportResponseSchema],
  ['progress.empty', topicProgressSchema],
  ['progress.put', topicProgressSchema],
  ['progress.draft', topicProgressDraftSchema],
];

const streamSchemas: Array<[string, z.ZodType]> = [
  ['chat.stream.ordinary', streamEventSchema],
  ['chat.stream.extraSearch', streamEventSchema],
  ['chat.stream.extraSearch.direct', streamEventSchema],
  ['chat.stream.extraSearch.invalidAction', streamEventSchema],
  ['chat.stream.providerError', streamEventSchema],
  ['reprocess.stream', streamEventSchema],
  ['summary.stream.done', summaryStreamEventSchema],
  ['summary.stream.providerError', summaryStreamEventSchema],
  ['prerequisites.stream.done', prerequisiteStreamEventSchema],
  ['prerequisites.stream.providerError', prerequisiteStreamEventSchema],
];

const errorBodies = [
  'topic.missing.error',
  'topic.create.validation.error',
  'reprocess.changedRequest.error',
  'path.select.stale.error',
  'proficiency.stale.error',
  'progress.stale.error',
  'chat.versionedWithoutSelection.error',
];

describe('captured backend payloads parse with the browser schemas', () => {
  test.each(responseSchemas)('%s parses without losing any field the backend wrote', (name, schema) => {
    const payload = body(name);
    expect(schema.parse(payload)).toEqual(payload);
  });

  test.each(streamSchemas)('every %s event parses without losing fields', (name, schema) => {
    const items = events(name);
    expect(items.length).toBeGreaterThan(0);
    for (const item of items) expect(schema.parse(item)).toEqual(item);
  });

  test.each(errorBodies)('%s surfaces the backend detail through the API client', async (name) => {
    const { status, body: payload } = entry(name);
    expect(status).toBeGreaterThanOrEqual(400);
    respondWith(name);
    const { detail } = payload as { detail: unknown };
    const expected =
      name === 'topic.create.validation.error'
        ? 'Name is required.'
        : typeof detail === 'string'
          ? detail
          : JSON.stringify(detail);
    await expect(api('/any', settingsSchema)).rejects.toThrow(expected);
  });

  test('the captured validation error is FastAPI’s structured detail array', () => {
    const { detail } = body('topic.create.validation.error') as { detail: unknown };
    expect(Array.isArray(detail)).toBe(true);
  });
});

describe('captured backend streams through the browser stream clients', () => {
  test.each([
    'chat.stream.ordinary',
    'chat.stream.extraSearch',
    'chat.stream.extraSearch.direct',
    'chat.stream.extraSearch.invalidAction',
    'reprocess.stream',
  ])('%s delivers every event and ends at done', async (name) => {
    respondWith(name);
    const received: StreamEvent[] = [];
    await stream('/topics/t/conversations/c/chat', {}, new AbortController().signal, (event) => received.push(event));
    expect(received).toEqual(events(name));
    expect(received.at(-1)?.type).toBe('done');
  });

  test('a captured provider error rejects with its message after delivering earlier text', async () => {
    respondWith('chat.stream.providerError');
    const received: StreamEvent[] = [];
    const errorEvent = events<{ type: string; message?: string }>('chat.stream.providerError').at(-1);
    expect(errorEvent?.type).toBe('error');
    await expect(
      stream('/topics/t/conversations/c/chat', {}, new AbortController().signal, (event) => received.push(event)),
    ).rejects.toThrow(errorEvent?.message ?? 'missing');
    expect(received.map((event) => event.type)).toEqual(['thinking', 'token']);
  });

  test('the captured extra-search stream reports deciding, searching and answering before text', () => {
    const stages = events<{ type: string; stage?: string }>('chat.stream.extraSearch')
      .filter((event) => event.type === 'evidence_status')
      .map((event) => event.stage);
    expect(stages).toEqual(['deciding', 'searching', 'answering']);
  });

  test('a captured regeneration replay is reported as already accepted without a stream', async () => {
    respondWith('reprocess.alreadyAccepted');
    const view = body('messages.versions') as { messages: Array<{ id: string }>; active_path_id: string };
    const revision = (body('messages.versions') as { session_revision: string }).session_revision;
    const onEvent = vi.fn();
    const onAccepted = vi.fn();
    const result = await reprocessChat(
      '/topics/t/conversations/c/reprocess',
      {
        request_id: crypto.randomUUID(),
        target_message_id: view.messages[0].id,
        path_id: view.active_path_id,
        session_revision: revision,
        question: 'Again',
        file_ids: [],
        model: 'journey-model',
        context_limit: 32768,
        extra_search: false,
      },
      new AbortController().signal,
      onEvent,
      onAccepted,
    );
    expect(result).toEqual(body('reprocess.alreadyAccepted'));
    expect(onEvent).not.toHaveBeenCalled();
    expect(onAccepted).toHaveBeenCalledTimes(1);
  });

  test.each(['summary.stream.done', 'summary.stream.providerError'])(
    '%s is delivered whole to the summary client',
    async (name) => {
      respondWith(name);
      const received: unknown[] = [];
      await streamDocumentSummary('/summary', {}, new AbortController().signal, (event) => received.push(event));
      expect(received).toEqual(events(name));
    },
  );

  test.each(['prerequisites.stream.done', 'prerequisites.stream.providerError'])(
    '%s passes the client’s attempt-identity checks',
    async (name) => {
      respondWith(name);
      const started = events<{ revision: string; section_id: string; attempt: PrerequisiteAttempt }>(name)[0];
      const received: unknown[] = [];
      await streamPrerequisites(
        started.attempt.topic_id,
        started.attempt.file_id,
        started.section_id,
        { revision: started.revision, model: 'journey-model', context_limit: 32768, think: null },
        new AbortController().signal,
        (event) => received.push(event),
      );
      expect(received).toEqual(events(name));
    },
  );
});

describe('captured backend responses through client-side cross-checks', () => {
  test('a captured historical prerequisite read carries no current eligibility', async () => {
    respondWith('prerequisites.saved');
    const saved = body('prerequisites.saved') as { topic_id: string; file_id: string; assessments: unknown[] };
    await expect(readSavedPrerequisites(saved.topic_id, saved.file_id, 'any')).resolves.toEqual(saved);
    expect(saved.assessments).toHaveLength(1);
  });

  test('a captured progress draft echoes its versioned selection', async () => {
    respondWith('progress.draft');
    const draft = body('progress.draft') as {
      revision: number;
      start_index: number;
      end_index: number;
      path_id: string;
      session_revision: string;
      message_ids: string[];
    };
    await expect(
      draftTopicProgress('topic', {
        conversation_id: 'deep',
        expected_revision: draft.revision,
        start_index: draft.start_index,
        end_index: draft.end_index,
        model: 'journey-model',
        context_limit: 32768,
        think: null,
        path_id: draft.path_id,
        session_revision: draft.session_revision,
        message_ids: draft.message_ids,
      }),
    ).resolves.toEqual(draft);
  });

  test('a captured learner-context update advances exactly one revision', async () => {
    respondWith('learnerContext.patch');
    const updated = body('learnerContext.patch') as { revision: number; include_cv: boolean };
    await expect(
      updateLearnerContext('topic', 'deep', { expected_revision: updated.revision - 1, include_cv: true }),
    ).resolves.toEqual(updated);
  });
});

test('every captured payload is asserted by this file', () => {
  for (const name of [...responseSchemas, ...streamSchemas].map(([key]) => key).concat(errorBodies)) entry(name);
  expect([...asserted].sort()).toEqual(Object.keys(capture).sort());
});
