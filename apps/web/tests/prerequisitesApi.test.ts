import { afterEach, describe, expect, test, vi } from 'vitest';
import {
  importPrerequisites,
  prerequisiteAssessmentSchema,
  prerequisiteStateSchema,
  prerequisiteStreamEventSchema,
  readPrerequisites,
  readSavedPrerequisites,
  streamPrerequisites,
} from '../src/api/prerequisites';
import { messageSchema } from '../src/api/types';

const sha = 'a'.repeat(64);
const source = { label: 'S1', unit_id: 'unit-1', source_refs: ['doc:section-1'], pages: [2] };
const requirement = {
  requirement_id: `req-${'b'.repeat(24)}`,
  concept: 'Basic Python',
  reason: 'The section uses short programs to explain the method.',
  question: 'Are you already comfortable with Basic Python?',
  source_labels: ['S1'],
  cv_background: 'not_stated',
  cv_source_labels: [],
  cv_quote: '',
  comfort: null,
  comfort_status: 'pending',
};
const attempt = {
  id: 'attempt-1',
  assessment_id: 'assessment-1',
  topic_id: 'topic-a',
  file_id: 'file-a',
  map_revision: sha,
  section_id: 'section-a',
  status: 'completed',
  started_at: '2026-10-13T10:00:00Z',
  finished_at: '2026-10-13T10:01:00Z',
  provenance: {
    prompt_version: 'section-prerequisites-v2',
    source_sha256: sha,
    runtime_policy_sha256: sha,
    cv_id: 'c'.repeat(32),
    cv_text_sha256: sha,
    goal: 'Learn the paper methods.',
    model: 'qwen-local',
  },
  diagnostic: null,
};
const assessment = {
  attempt_id: attempt.id,
  assessment_id: attempt.assessment_id,
  topic_id: attempt.topic_id,
  file_id: attempt.file_id,
  map_revision: attempt.map_revision,
  section_id: attempt.section_id,
  cv_id: attempt.provenance.cv_id,
  cv_text_sha256: sha,
  source_sha256: sha,
  overview: 'A brief conceptual orientation before reading this section.',
  requirements: [requirement],
  sources: [source],
  finished_at: attempt.finished_at,
};
const emptyState = {
  schema_version: 1,
  topic_id: 'topic-a',
  file_id: 'file-a',
  map_revision: null,
  selected_cv: null,
  attempts: [],
  assessments: [],
  current_assessment: null,
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

function streamResponse(lines: object[]) {
  const bytes = new TextEncoder().encode(lines.map((line) => JSON.stringify(line)).join('\n') + '\n');
  return new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(bytes.slice(0, 19));
        controller.enqueue(bytes.slice(19));
        controller.close();
      },
    }),
    { headers: { 'Content-Type': 'application/x-ndjson' } },
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('prerequisite API contracts', () => {
  test('accepts absent map/CV and no saved attempts as an explicit empty state', () => {
    expect(prerequisiteStateSchema.parse(emptyState)).toEqual(emptyState);
    expect(
      prerequisiteStateSchema.parse({
        ...emptyState,
        map_revision: sha,
        selected_cv: { id: 'c'.repeat(32), original_name: 'Resume.pdf', extracted_sha256: sha },
        attempts: [attempt],
        assessments: [assessment],
        current_assessment: assessment,
      }).current_assessment?.assessment_id,
    ).toBe('assessment-1');
  });

  test('keeps generated questions pending and does not accept a generated comfort answer', () => {
    expect(prerequisiteAssessmentSchema.parse(assessment).requirements[0]).toMatchObject({
      question: 'Are you already comfortable with Basic Python?',
      comfort: null,
      comfort_status: 'pending',
    });
    expect(
      prerequisiteAssessmentSchema.safeParse({
        ...assessment,
        requirements: [{ ...requirement, comfort: 'comfortable' }],
      }).success,
    ).toBe(false);
    expect(
      prerequisiteAssessmentSchema.safeParse({
        ...assessment,
        requirements: [{ ...requirement, cv_background: 'mentioned', cv_source_labels: [], cv_quote: '' }],
      }).success,
    ).toBe(false);
  });

  test('reads the optional section-filtered state using encoded path segments', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(emptyState));
    vi.stubGlobal('fetch', fetchMock);
    await readPrerequisites('topic/one', 'file one', 'section/one');
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/topics/topic%2Fone/files/file%20one/prerequisites?section_id=section%2Fone',
      {},
    );
  });

  test('reads saved history by exact assessment without requesting current CV or map eligibility', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(emptyState));
    vi.stubGlobal('fetch', fetchMock);
    await readSavedPrerequisites('topic/one', 'file one', 'assessment/one');
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/topics/topic%2Fone/files/file%20one/prerequisites?assessment_id=assessment%2Fone',
      {},
    );
  });

  test('streams started, progress and validated terminal assessment without exposing raw model tokens', async () => {
    const generatingAttempt = { ...attempt, status: 'generating', finished_at: null };
    const completedAttempt = attempt;
    const events = [
      {
        type: 'started',
        attempt_id: attempt.id,
        revision: sha,
        section_id: attempt.section_id,
        attempt: generatingAttempt,
      },
      { type: 'progress', attempt_id: attempt.id, phase: 'generating' },
      { type: 'done', attempt_id: attempt.id, assessment, proficiency_revision: 9, attempt: completedAttempt },
    ];
    const fetchMock = vi.fn().mockResolvedValue(streamResponse(events));
    vi.stubGlobal('fetch', fetchMock);
    const received: unknown[] = [];
    await streamPrerequisites(
      'topic-a',
      'file-a',
      'section-a',
      { revision: sha, model: 'qwen-local', context_limit: 8192, think: false, goal: 'Read critically' },
      new AbortController().signal,
      (event) => received.push(event),
    );
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/topics/topic-a/files/file-a/map/sections/section-a/prerequisites',
      expect.objectContaining({ method: 'POST', headers: { 'Content-Type': 'application/json' } }),
    );
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toEqual({
      revision: sha,
      model: 'qwen-local',
      context_limit: 8192,
      think: false,
      goal: 'Read critically',
    });
    expect(received.map((event) => (event as { type: string }).type)).toEqual(['started', 'progress', 'done']);
    expect(
      prerequisiteStreamEventSchema.safeParse({ type: 'token', attempt_id: attempt.id, text: 'raw model output' })
        .success,
    ).toBe(false);
    expect(
      prerequisiteStreamEventSchema.safeParse({ type: 'thinking', attempt_id: attempt.id, text: 'private chain' })
        .success,
    ).toBe(false);
  });

  test('rejects malformed streams and EOF before a terminal event', async () => {
    const malformed = streamResponse([{ type: 'token', attempt_id: attempt.id, text: 'raw answer' }]);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(malformed));
    await expect(
      streamPrerequisites(
        'topic-a',
        'file-a',
        'section-a',
        { revision: sha, model: 'qwen-local' },
        new AbortController().signal,
        () => undefined,
      ),
    ).rejects.toThrow();

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        streamResponse([
          {
            type: 'started',
            attempt_id: attempt.id,
            revision: sha,
            section_id: attempt.section_id,
            attempt: { ...attempt, status: 'generating', finished_at: null },
          },
          { type: 'progress', attempt_id: attempt.id, phase: 'generating' },
        ]),
      ),
    );
    await expect(
      streamPrerequisites(
        'topic-a',
        'file-a',
        'section-a',
        { revision: sha, model: 'qwen-local' },
        new AbortController().signal,
        () => undefined,
      ),
    ).rejects.toThrow(/ended before/i);
  });

  test('delivers a terminal generation error without exposing its failed attempt as an assessment', async () => {
    const failedAttempt = {
      ...attempt,
      status: 'error',
      diagnostic: 'The local model could not complete prerequisite generation.',
    };
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        streamResponse([
          {
            type: 'started',
            attempt_id: attempt.id,
            revision: sha,
            section_id: attempt.section_id,
            attempt: { ...attempt, status: 'generating', finished_at: null },
          },
          { type: 'error', attempt_id: attempt.id, message: failedAttempt.diagnostic, attempt: failedAttempt },
        ]),
      ),
    );
    const received: unknown[] = [];
    await streamPrerequisites(
      'topic-a',
      'file-a',
      'section-a',
      { revision: sha, model: 'qwen-local' },
      new AbortController().signal,
      (event) => received.push(event),
    );
    expect(received.map((event) => (event as { type: string }).type)).toEqual(['started', 'error']);
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        streamResponse([
          {
            type: 'started',
            attempt_id: attempt.id,
            revision: sha,
            section_id: attempt.section_id,
            attempt: { ...attempt, status: 'generating', finished_at: null },
          },
          {
            type: 'done',
            attempt_id: attempt.id,
            assessment,
            proficiency_revision: 9,
            attempt: { ...attempt, assessment_id: 'another-assessment' },
          },
        ]),
      ),
    );
    await expect(
      streamPrerequisites(
        'topic-a',
        'file-a',
        'section-a',
        { revision: sha, model: 'qwen-local' },
        new AbortController().signal,
        () => undefined,
      ),
    ).rejects.toThrow(/does not match its assessment attempt/i);
  });

  test('validates imported snapshots and exact destination/assessment identities', async () => {
    const importedMessage = {
      role: 'user',
      content:
        'Saved prerequisites — Results\nSuggestions are model-inferred, not verified prerequisites or proof of mastery.',
      prerequisite_import: {
        schema_version: 1,
        import_id: 'd'.repeat(64),
        conversation_id: 'conversation-a',
        topic_id: 'topic-a',
        file_id: 'file-a',
        assessment_id: 'assessment-1',
        map_revision: sha,
        section_id: 'section-a',
        section_title: 'Results',
        goal: 'Learn the paper methods.',
        model: 'qwen-local',
        assessment_finished_at: '2026-10-13T10:01:00Z',
        imported_at: '2026-10-13T10:02:00Z',
        sources: [source],
        content_sha256: sha,
      },
    };
    expect(messageSchema.safeParse(importedMessage).success).toBe(true);
    expect(
      messageSchema.safeParse({
        ...importedMessage,
        prerequisite_import: { ...importedMessage.prerequisite_import, schema_version: 2 },
      }).success,
    ).toBe(false);
    const learnerContext = { schema_version: 1, revision: 4, include_cv: false, active_assessment: null };
    const response = {
      conversation_id: 'conversation-a',
      imported: true,
      message: importedMessage,
      messages: [importedMessage],
      learner_context: learnerContext,
    };
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(response));
    vi.stubGlobal('fetch', fetchMock);
    await importPrerequisites('topic-a', 'conversation-a', {
      file_id: 'file-a',
      assessment_id: 'assessment-1',
      revision: sha,
      section_id: 'section-a',
      expected_revision: 4,
    });
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/topics/topic-a/conversations/conversation-a/prerequisite-imports',
      expect.objectContaining({ method: 'POST' }),
    );
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toEqual({
      file_id: 'file-a',
      assessment_id: 'assessment-1',
      revision: sha,
      section_id: 'section-a',
      expected_revision: 4,
    });
  });

  test('imports onto the captured chat path and preserves its canonical version metadata', async () => {
    const messageId = '11111111-1111-4111-8111-111111111111';
    const pathId = '22222222-2222-4222-8222-222222222222';
    const importedMessage = {
      id: messageId,
      role: 'user',
      content: 'Saved prerequisite snapshot.',
      prerequisite_import: {
        schema_version: 1,
        import_id: 'd'.repeat(64),
        conversation_id: 'conversation-a',
        topic_id: 'topic-a',
        file_id: 'file-a',
        assessment_id: 'assessment-1',
        map_revision: sha,
        section_id: 'section-a',
        section_title: 'Results',
        goal: 'Learn the paper methods.',
        model: 'qwen-local',
        assessment_finished_at: '2026-10-13T10:01:00Z',
        imported_at: '2026-10-13T10:02:00Z',
        sources: [source],
        content_sha256: sha,
      },
    };
    const response = {
      conversation_id: 'conversation-a',
      imported: true,
      message: importedMessage,
      messages: [importedMessage],
      learner_context: { schema_version: 1, revision: 4, include_cv: false, active_assessment: null },
      context: null,
      session_revision: 'b'.repeat(64),
      active_path_id: pathId,
      paths: [{ id: pathId, message_ids: [messageId] }],
      versions: [
        {
          question_message_id: messageId,
          alternatives: [{ message_id: messageId, path_id: pathId, status: 'saved', selected: true }],
        },
      ],
    };
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(response));
    vi.stubGlobal('fetch', fetchMock);

    const result = await importPrerequisites('topic-a', 'conversation-a', {
      file_id: 'file-a',
      assessment_id: 'assessment-1',
      revision: sha,
      section_id: 'section-a',
      expected_revision: 4,
      path_id: pathId,
      session_revision: 'c'.repeat(64),
    });

    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toMatchObject({
      path_id: pathId,
      session_revision: 'c'.repeat(64),
    });
    expect(result.active_path_id).toBe(pathId);
    expect(result.session_revision).toBe('b'.repeat(64));
    expect(result.paths?.[0].message_ids).toEqual([messageId]);
    expect(() =>
      importPrerequisites('topic-a', 'conversation-a', {
        file_id: 'file-a',
        assessment_id: 'assessment-1',
        revision: sha,
        section_id: 'section-a',
        expected_revision: 4,
        path_id: pathId,
      }),
    ).toThrow();
  });
});

test.each([undefined, 'interrupted'])(
  'accepts a non-actionable uncertainty error with attempt status %s',
  async (status) => {
    const error = {
      type: 'error',
      attempt_id: attempt.id,
      message: 'Could not verify whether prerequisites were saved.',
      ...(status ? { attempt: { ...attempt, status, diagnostic: 'Interrupted' } } : {}),
    };
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        streamResponse([
          {
            type: 'started',
            attempt_id: attempt.id,
            revision: sha,
            section_id: attempt.section_id,
            attempt: { ...attempt, status: 'generating', finished_at: null },
          },
          error,
        ]),
      ),
    );
    const received: unknown[] = [];
    await streamPrerequisites(
      'topic-a',
      'file-a',
      'section-a',
      { revision: sha, model: 'qwen-local' },
      new AbortController().signal,
      (event) => received.push(event),
    );
    expect(received).toEqual([expect.objectContaining({ type: 'started' }), error]);
    expect(received.some((event) => (event as { type: string }).type === 'done')).toBe(false);
  },
);

describe('prerequisite stream and saved-read identity guards', () => {
  type Event = Record<string, unknown>;
  const started = (): Event => ({
    type: 'started',
    attempt_id: attempt.id,
    revision: sha,
    section_id: attempt.section_id,
    attempt: { ...attempt, status: 'generating', finished_at: null },
  });
  const done = (): Event => ({
    type: 'done',
    attempt_id: attempt.id,
    assessment,
    proficiency_revision: 9,
    attempt,
  });
  const failed = (): Event => ({
    type: 'error',
    attempt_id: attempt.id,
    message: 'failed',
    attempt: { ...attempt, status: 'error', diagnostic: 'failed' },
  });
  const other = 'f'.repeat(64);
  const withAttempt = (event: Event, change: Record<string, unknown>) => ({
    ...event,
    attempt: { ...(event.attempt as object), ...change },
  });
  const withAssessment = (event: Event, change: Record<string, unknown>) => ({
    ...event,
    assessment: { ...(event.assessment as object), ...change },
  });
  const run = (events: Event[]) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(streamResponse(events)));
    return streamPrerequisites(
      'topic-a',
      'file-a',
      'section-a',
      { revision: sha, model: 'qwen-local' },
      new AbortController().signal,
      () => undefined,
    );
  };

  test('the unmodified sequences are accepted', async () => {
    await expect(run([started(), done()])).resolves.toBeUndefined();
    await expect(run([started(), failed()])).resolves.toBeUndefined();
  });

  test.each<[string, Event[]]>([
    ['a stream that does not begin with started', [done()]],
    ['a started attempt with another id', [withAttempt(started(), { id: 'attempt-2' }), done()]],
    [
      'a started attempt that is not generating',
      [withAttempt(started(), { status: 'completed', finished_at: attempt.finished_at }), done()],
    ],
    ['a started attempt for another map revision', [withAttempt(started(), { map_revision: other }), done()]],
    ['a started attempt for another section', [withAttempt(started(), { section_id: 'section-b' }), done()]],
    [
      'a start for another requested revision',
      [{ ...withAttempt(started(), { map_revision: other }), revision: other }],
    ],
    [
      'a start for another requested section',
      [{ ...withAttempt(started(), { section_id: 'section-b' }), section_id: 'section-b' }],
    ],
    ['a started attempt for another topic', [withAttempt(started(), { topic_id: 'topic-b' }), done()]],
    ['a started attempt for another file', [withAttempt(started(), { file_id: 'file-b' }), done()]],
  ])('rejects %s', async (_name, events) => {
    await expect(run(events)).rejects.toThrow(
      /did not start with an attempt|start does not match its attempt identity/,
    );
  });

  test('rejects a later event for another attempt', async () => {
    await expect(run([started(), { type: 'progress', attempt_id: 'attempt-2', phase: 'generating' }])).rejects.toThrow(
      'Prerequisite stream changed attempt identity.',
    );
  });

  test.each<[string, Event]>([
    ['another attempt record', withAttempt(done(), { id: 'attempt-2' })],
    ['an attempt from another model', withAttempt(done(), { provenance: { ...attempt.provenance, model: 'other' } })],
    ['an attempt that is not completed', withAttempt(done(), { status: 'error' })],
    ['an assessment for another attempt', withAssessment(done(), { attempt_id: 'attempt-2' })],
    ['an assessment for another topic', withAssessment(done(), { topic_id: 'topic-b' })],
    ['an assessment for another file', withAssessment(done(), { file_id: 'file-b' })],
    ['an assessment for another map revision', withAssessment(done(), { map_revision: other })],
    ['an assessment for another section', withAssessment(done(), { section_id: 'section-b' })],
    ['an assessment finished at another time', withAssessment(done(), { finished_at: '2026-10-13T10:02:00Z' })],
    ['an assessment for another CV', withAssessment(done(), { cv_id: 'd'.repeat(32) })],
    ['an assessment for other CV text', withAssessment(done(), { cv_text_sha256: other })],
    ['an assessment for other source text', withAssessment(done(), { source_sha256: other })],
  ])('rejects a completion carrying %s', async (_name, terminal) => {
    await expect(run([started(), terminal])).rejects.toThrow(
      'Completed prerequisite event does not match its assessment attempt.',
    );
  });

  test.each<[string, Event]>([
    ['another attempt record', withAttempt(failed(), { id: 'attempt-2' })],
    ['an attempt from another source', withAttempt(failed(), { provenance: { ...attempt.provenance, goal: 'Other' } })],
    ['an attempt that reports completion', withAttempt(failed(), { status: 'completed' })],
  ])('rejects a failure carrying %s', async (_name, terminal) => {
    await expect(run([started(), terminal])).rejects.toThrow('Failed prerequisite event does not match its attempt.');
  });

  test.each([
    ['a current map revision', { map_revision: sha }],
    ['a selected CV', { selected_cv: { id: 'c'.repeat(32), original_name: 'Resume.pdf', extracted_sha256: sha } }],
    [
      'the full current state',
      {
        map_revision: sha,
        selected_cv: { id: 'c'.repeat(32), original_name: 'Resume.pdf', extracted_sha256: sha },
        assessments: [assessment],
        attempts: [attempt],
        current_assessment: assessment,
      },
    ],
  ])('a saved-assessment read that returns %s is refused', async (_name, change) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ ...emptyState, ...change })));
    await expect(readSavedPrerequisites('topic-a', 'file-a', 'assessment-1')).rejects.toThrow(
      'Saved assessment retrieval returned current source eligibility. Reload and retry.',
    );
  });
});
