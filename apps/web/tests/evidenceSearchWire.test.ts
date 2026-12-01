import directCapture from './fixtures/evidenceSearch/direct.json';
import invalidCapture from './fixtures/evidenceSearch/invalid.json';
import searchCapture from './fixtures/evidenceSearch/search.json';
import { describe, expect, test } from 'vitest';
import { messagesResponseSchema, modelsResponseSchema, streamEventSchema } from '../src/api/types';

const captures = [directCapture, searchCapture, invalidCapture];

function asRecord(value: unknown): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new Error('Expected a captured object.');
  }
  return value as Record<string, unknown>;
}

function capturedEvents(capture: unknown): unknown[] {
  const value = asRecord(capture).events;
  if (!Array.isArray(value)) throw new Error('Capture is missing its event list.');
  return value;
}

function capturedSaved(capture: unknown): unknown {
  return asRecord(capture).saved;
}

describe('captured optional evidence-search wire contract', () => {
  test('captured progress, token and terminal events parse without changing their payloads', () => {
    for (const capture of captures) {
      for (const event of capturedEvents(capture)) {
        expect(streamEventSchema.parse(event)).toEqual(event);
      }
    }
  });

  test('captured saved records retain typed version-one metadata and source labels', () => {
    for (const capture of captures) {
      expect(messagesResponseSchema.parse(capturedSaved(capture))).toEqual(capturedSaved(capture));
    }
    const direct = messagesResponseSchema.parse(capturedSaved(directCapture));
    expect(direct.messages[1].retrieval?.evidence_search?.outcome).toBe('direct_answer');
    expect(direct.messages[1].retrieval?.citations[0].source_label).toBe('E1');
  });

  test('nested version-one evidence metadata rejects malformed and unknown fields', () => {
    const saved = asRecord(structuredClone<unknown>(capturedSaved(directCapture)));
    const messages = saved.messages;
    if (!Array.isArray(messages)) throw new Error('Capture is missing saved messages.');
    const assistant = asRecord(messages[1]);
    const retrieval = asRecord(assistant.retrieval);
    const evidenceSearch = asRecord(retrieval.evidence_search);
    evidenceSearch.generation_count = 'one';
    expect(messagesResponseSchema.safeParse(saved).success).toBe(false);

    const withUnknown = asRecord(structuredClone<unknown>(capturedSaved(directCapture)));
    const unknownMessages = withUnknown.messages;
    if (!Array.isArray(unknownMessages)) throw new Error('Capture is missing saved messages.');
    const unknownAssistant = asRecord(unknownMessages[1]);
    const unknownRetrieval = asRecord(unknownAssistant.retrieval);
    asRecord(unknownRetrieval.evidence_search).unrecognized = true;
    expect(messagesResponseSchema.safeParse(withUnknown).success).toBe(false);
  });

  test('old stored records and optional citation labels remain compatible', () => {
    const legacy = {
      messages: [
        {
          role: 'assistant',
          content: 'Legacy answer.',
          retrieval: {
            mode: 'keyword',
            warning: null,
            citations: [
              {
                chunk_id: 'f1:0',
                file_id: 'f1',
                file_name: 'notes.pdf',
                headings: [],
                pages: [],
                bboxes: [],
                assets: [],
                text: 'A legacy source excerpt.',
              },
            ],
            evidence_search: null,
          },
        },
      ],
    };
    expect(messagesResponseSchema.parse(legacy)).toMatchObject(legacy);
    expect(
      streamEventSchema.parse({
        type: 'done',
        model: 'local',
        retrieval: { mode: 'keyword', warning: null, citations: [] },
      }),
    ).toMatchObject({ type: 'done' });
  });

  test('native provenance is additive and validated separately from structured declarations', () => {
    const saved = asRecord(structuredClone<unknown>(capturedSaved(directCapture)));
    const messages = saved.messages;
    if (!Array.isArray(messages)) throw new Error('Capture is missing messages.');
    const retrieval = asRecord(asRecord(messages[1]).retrieval);
    retrieval.tool_transport = 'native';
    retrieval.inline_source_labels = ['E1'];
    asRecord(retrieval.evidence_search).declared_source_labels = [];
    expect(messagesResponseSchema.parse(saved)).toEqual(saved);
    retrieval.tool_transport = 'arbitrary';
    expect(messagesResponseSchema.safeParse(saved).success).toBe(false);
    retrieval.tool_transport = 'native';
    retrieval.inline_source_labels = [1];
    expect(messagesResponseSchema.safeParse(saved).success).toBe(false);
  });

  test('model tool capability is optional for legacy records and strictly boolean', () => {
    const model = { id: 'local', name: 'local', thinking: { type: 'none' } };
    expect(modelsResponseSchema.parse({ models: [model] }).models[0]).toEqual(model);
    expect(modelsResponseSchema.parse({ models: [{ ...model, tools: true }] }).models[0].tools).toBe(true);
    expect(modelsResponseSchema.safeParse({ models: [{ ...model, tools: 'yes' }] }).success).toBe(false);
  });

  test('public evidence status accepts only documented stages and safe warning text', () => {
    expect(streamEventSchema.parse({ type: 'evidence_status', stage: 'searching' })).toEqual({
      type: 'evidence_status',
      stage: 'searching',
    });
    expect(
      streamEventSchema.parse({
        type: 'evidence_status',
        stage: 'answering',
        warning: 'No additional passage matched the request.',
      }),
    ).toMatchObject({ type: 'evidence_status', stage: 'answering' });
    expect(streamEventSchema.safeParse({ type: 'evidence_status', stage: 'retrieving' }).success).toBe(false);
  });
});
