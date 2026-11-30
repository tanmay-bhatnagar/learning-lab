import { describe, expect, test } from 'vitest';
import {
  savedSummarySchema,
  summaryStreamEventSchema,
  type MapSection,
  type SummaryAttempt,
  type SummaryStreamEvent,
} from '../src/api/documentMap';
import { foldSummaryEvent, sectionSummaryState, type SummaryIdentity } from '../src/state/documentMap';
import contract from './fixtures/document-summary-import-contract.json';
import mapFixture from './fixtures/documentMapApi.json';

type Of<T extends SummaryStreamEvent['type']> = Extract<SummaryStreamEvent, { type: T }>;

const events = contract.summary_events.map((event) => summaryStreamEventSchema.parse(event));
const started = events[0] as Of<'started'>;
const thinking = events[1] as Of<'thinking'>;
const token = events[2] as Of<'token'>;
const done = events[3] as Of<'done'>;
const otherRevision = 'b'.repeat(64);
const scope: SummaryIdentity = {
  topic: 'topic-a',
  fileId: 'synthetic-paper',
  revision: started.revision,
  sectionId: started.section_id,
};
const section = { ...mapFixture.build_response.map.sections[0], id: started.section_id } as MapSection;
const savedSummary = savedSummarySchema.parse(contract.summary);
const failedAttempt: SummaryAttempt = {
  ...started.attempt,
  status: 'error',
  content: 'partial text',
  finished_at: '2026-10-05T07:53:00Z',
  error: 'synthetic failure',
};
const error = (attempt?: Partial<SummaryAttempt>): Of<'error'> => ({
  type: 'error',
  attempt_id: started.attempt_id,
  message: 'synthetic failure',
  ...(attempt ? { attempt: { ...failedAttempt, ...attempt } } : {}),
});

const idle = () => ({ ...sectionSummaryState(scope, section), error: 'earlier failure' });
const active = () => foldSummaryEvent(idle(), started, scope);

describe('section summary event fold', () => {
  test('a valid sequence adopts the attempt, streams text and thinking, and saves the summary', () => {
    const generating = active();
    expect(generating).toMatchObject({ attempt: started.attempt, content: '', thinking: '', error: '' });
    const streamed = foldSummaryEvent(foldSummaryEvent(generating, thinking, scope), token, scope);
    expect(streamed).toMatchObject({ content: token.text, thinking: thinking.text });
    const finished = foldSummaryEvent({ ...streamed, error: 'stale' }, done, scope);
    expect(finished).toMatchObject({ summary: done.summary, attempt: done.attempt, content: done.summary.content });
    expect(finished.error).toBe('');
  });

  test('regenerating after a failed attempt clears its partial text, thinking and error', () => {
    const restored = { ...sectionSummaryState(scope, { ...section, latest_attempt: failedAttempt }), thinking: 'old' };
    expect(restored).toMatchObject({ content: 'partial text', error: 'synthetic failure' });
    expect(foldSummaryEvent(restored, started, scope)).toMatchObject({
      attempt: started.attempt,
      content: '',
      thinking: '',
      error: '',
    });
  });

  test.each<[string, Partial<SummaryIdentity>]>([
    ['topic', { topic: 'topic-b' }],
    ['file', { fileId: 'other-paper' }],
    ['revision', { revision: otherRevision }],
    ['section', { sectionId: 'section-other' }],
  ])('every event is ignored once the current %s differs from the state', (_name, change) => {
    const current = { ...scope, ...change };
    for (const state of [idle(), active()]) {
      for (const event of [started, thinking, token, done, error()]) {
        expect(foldSummaryEvent(state, event, current)).toBe(state);
      }
    }
  });

  test.each<[string, Of<'started'>]>([
    ['another requested revision', { ...started, revision: otherRevision }],
    ['another requested section', { ...started, section_id: 'section-other' }],
    ['an attempt id that disagrees with the event', { ...started, attempt_id: 'attempt-other' }],
    ['an attempt for another revision', { ...started, attempt: { ...started.attempt, revision: otherRevision } }],
    ['an attempt for another section', { ...started, attempt: { ...started.attempt, section_id: 'section-other' } }],
    ['an attempt that is not generating', { ...started, attempt: failedAttempt }],
  ])('a start with %s is ignored', (_name, event) => {
    const state = idle();
    expect(foldSummaryEvent(state, event, scope)).toBe(state);
  });

  test('text and thinking for another attempt are ignored', () => {
    const state = active();
    expect(foldSummaryEvent(state, { ...token, attempt_id: 'attempt-other' }, scope)).toBe(state);
    expect(foldSummaryEvent(state, { ...thinking, attempt_id: 'attempt-other' }, scope)).toBe(state);
  });

  test.each<[string, Of<'done'>]>([
    ['a summary for another attempt', { ...done, summary: { ...done.summary, id: 'attempt-other' } }],
    ['a summary for another revision', { ...done, summary: { ...done.summary, revision: otherRevision } }],
    ['a summary for another section', { ...done, summary: { ...done.summary, section_id: 'section-other' } }],
    ['another attempt record', { ...done, attempt: { ...done.attempt, id: 'attempt-other' } }],
    ['an attempt that is not completed', { ...done, attempt: failedAttempt }],
    ['an attempt for another revision', { ...done, attempt: { ...done.attempt, revision: otherRevision } }],
    ['an attempt for another section', { ...done, attempt: { ...done.attempt, section_id: 'section-other' } }],
  ])('a completion with %s is ignored', (_name, event) => {
    const state = active();
    expect(foldSummaryEvent(state, event, scope)).toBe(state);
  });

  test.each<[string, Of<'error'>]>([
    ['another attempt record', error({ id: 'attempt-other' })],
    ['an attempt for another revision', error({ revision: otherRevision })],
    ['an attempt for another section', error({ section_id: 'section-other' })],
    ['an attempt that reports completion', error({ status: 'completed' })],
  ])('a failure with %s is ignored', (_name, event) => {
    const state = active();
    expect(foldSummaryEvent(state, event, scope)).toBe(state);
  });

  test('a failure shows its message, adopting a matching failed attempt and keeping a prior saved summary', () => {
    const withPrior = foldSummaryEvent(
      sectionSummaryState(scope, { ...section, last_summary: savedSummary }),
      started,
      scope,
    );
    expect(foldSummaryEvent(withPrior, error(), scope)).toEqual({ ...withPrior, error: 'synthetic failure' });
    for (const status of ['error', 'cancelled', 'interrupted'] as const) {
      const failed = foldSummaryEvent(withPrior, error({ status }), scope);
      expect(failed).toMatchObject({ attempt: { status }, error: 'synthetic failure', summary: savedSummary });
    }
  });
});

describe('restoring section summary state', () => {
  test.each<[SummaryAttempt['status'], string, string]>([
    ['generating', 'partial text', ''],
    ['error', 'partial text', 'synthetic failure'],
    ['cancelled', 'partial text', 'synthetic failure'],
    ['interrupted', 'partial text', ''],
    ['completed', '', ''],
  ])('a latest %s attempt restores content %j and error %j', (status, content, message) => {
    const restored = sectionSummaryState(scope, {
      ...section,
      latest_attempt: { ...failedAttempt, status },
      last_summary: savedSummary,
    });
    expect(restored).toEqual({
      ...scope,
      attempt: { ...failedAttempt, status },
      summary: savedSummary,
      content,
      thinking: '',
      error: message,
    });
  });

  test('no section or no attempt restores an empty state for the scope', () => {
    const empty = { ...scope, attempt: null, summary: null, content: '', thinking: '', error: '' };
    expect(sectionSummaryState(scope, null)).toEqual(empty);
    expect(sectionSummaryState(scope, { ...section, latest_attempt: null, last_summary: null })).toEqual(empty);
  });
});
