import { expect, test } from 'vitest';
import type { Model, Settings } from '../src/api/types';
import {
  APP_CONTEXT_MAX,
  modelLabel,
  modelSelection,
  normalizeSettings,
  quantizationLabel,
  validateContext,
  thinkingValue,
  chatRequest,
} from '../src/modelControls';
import { validatePdfs, MAX_PDF_BYTES } from '../src/uploads';
import { canSaveLearningGoal, MAX_LEARNING_GOAL_CHARS } from '../src/learningGoal';

const SAVED_CONTEXT_LIMIT = 8192;
const qwen: Model = { id: 'qwen3.5:9b-q4_K_M', name: 'qwen3.5:9b-q4_K_M', thinking: { type: 'toggle' } };
const savedSettings: Settings = {
  model: 'previous',
  context_limit: SAVED_CONTEXT_LIMIT,
  parser: 'anydoc',
  embedding_model: 'nomic-embed-text',
  retrieval_top_k: 6,
};

test('model labels prefer server display name and format known IDs without technical quantization suffixes', () => {
  expect(modelLabel(qwen)).toBe('Qwen 3.5 · 9B · 4-bit');
  expect(modelLabel('qwen3.5:4b-q8_0')).toBe('Qwen 3.5 · 4B · 8-bit');
  expect(modelLabel({ ...qwen, display_name: 'Custom model' })).toBe('Custom model');
  expect(modelLabel('gpt-oss:20b')).toBe('GPT-OSS · 20B');
  expect(modelLabel('unknown-model:latest')).toBe('unknown-model');
  expect(quantizationLabel('q4_K_M')).toBe('4-bit');
  expect(quantizationLabel('fp16')).toBeUndefined();
});

test('app context default and maximum stay at 32768 regardless of model metadata', () => {
  const saved = { ...savedSettings };
  const selected = modelSelection(saved, qwen);
  expect(saved).toEqual(savedSettings);
  expect(selected).toEqual({ ...savedSettings, model: qwen.id, context_limit: APP_CONTEXT_MAX });
  for (const value of [1024, 8192, APP_CONTEXT_MAX]) expect(validateContext(value)).toBeUndefined();
  for (const value of [1023, APP_CONTEXT_MAX + 1, NaN, 2048.5]) {
    expect(validateContext(value)).toBe('Context size must be a whole number between 1,024 and 32,768.');
  }
});

test('saved 8192 context remains an explicit setting during initialization', () => {
  const defaults = { embedding_model: 'nomic-embed-text', retrieval_top_k: 6 };
  expect(
    normalizeSettings({ model: 'qwen3.5:9b-q4_K_M', context_limit: SAVED_CONTEXT_LIMIT, parser: 'anydoc' }),
  ).toEqual({
    settings: { model: 'qwen3.5:9b-q4_K_M', context_limit: SAVED_CONTEXT_LIMIT, parser: 'anydoc', ...defaults },
    migrated: false,
  });
  expect(normalizeSettings({ model: 'qwen3.5:9b-q4_K_M', context_limit: APP_CONTEXT_MAX, parser: 'anydoc' })).toEqual({
    settings: { model: 'qwen3.5:9b-q4_K_M', context_limit: APP_CONTEXT_MAX, parser: 'anydoc', ...defaults },
    migrated: false,
  });
  expect(normalizeSettings({ model: 'qwen3.5:9b-q4_K_M', context_limit: 16384, parser: 'anydoc' }).migrated).toBe(
    false,
  );
});

test('next chat request uses saved selected model/context and actual thinking capabilities', () => {
  const settings = modelSelection(savedSettings, qwen);
  expect(chatRequest(settings, qwen, { [qwen.id]: true }, 'Hello', ['pdf1'])).toEqual({
    message: 'Hello',
    file_ids: ['pdf1'],
    model: qwen.id,
    context_limit: APP_CONTEXT_MAX,
    think: true,
  });
  expect(chatRequest(settings, qwen, { [qwen.id]: true }, 'Hello', ['pdf1'], true)).toEqual({
    message: 'Hello',
    file_ids: ['pdf1'],
    model: qwen.id,
    think: true,
    context_limit: APP_CONTEXT_MAX,
    extra_search: true,
  });
  expect(thinkingValue(qwen, { [qwen.id]: 'high' })).toBe(false);
  const oss: Model = {
    id: 'gpt-oss:20b',
    name: 'gpt-oss:20b',
    thinking: { type: 'levels', levels: ['low', 'medium', 'high'] },
  };
  expect(thinkingValue(oss, { [oss.id]: 'high' })).toBe('high');
  expect(thinkingValue(oss, { [oss.id]: true })).toBe('low');
  expect(thinkingValue({ ...qwen, thinking: { type: 'none' } }, {})).toBeUndefined();
  expect(
    thinkingValue(
      { ...qwen, thinking: { type: 'levels', levels: ['low', 'medium', 'high'] } },
      { [qwen.id]: 'medium' },
    ),
  ).toBe('medium');
});

test('learning goal saves only a changed, bounded draft for a fully loaded idle topic', () => {
  const ready = { hasTopic: true, topicReady: true, busy: false, draft: 'Learn eigenvectors', saved: '' };
  expect(canSaveLearningGoal(ready)).toBe(true);
  expect(canSaveLearningGoal({ ...ready, topicReady: false })).toBe(false);
  expect(canSaveLearningGoal({ ...ready, hasTopic: false })).toBe(false);
  expect(canSaveLearningGoal({ ...ready, busy: true })).toBe(false);
  expect(canSaveLearningGoal({ ...ready, saved: ready.draft })).toBe(false);
  expect(canSaveLearningGoal({ ...ready, draft: 'x'.repeat(MAX_LEARNING_GOAL_CHARS) })).toBe(true);
  expect(canSaveLearningGoal({ ...ready, draft: 'x'.repeat(MAX_LEARNING_GOAL_CHARS + 1) })).toBe(false);
  expect(canSaveLearningGoal({ ...ready, draft: '', saved: 'Old goal' })).toBe(true);
});

test('PDF browse/drop validation accepts valid PDFs including blank browser MIME', async () => {
  await expect(
    validatePdfs([
      new File(['%PDF-1.7\ncontent'], 'Reading.PDF', { type: 'application/pdf' }),
      new File(['%PDF-1.4'], 'second.pdf'),
    ]),
  ).resolves.toBeUndefined();
});

test('PDF validation rejects wrong extension, MIME, empty, oversized, and disguised files before upload', async () => {
  const oversized = new File(['%PDF-'], 'large.pdf', { type: 'application/pdf' });
  Object.defineProperty(oversized, 'size', { value: MAX_PDF_BYTES + 1 });
  const cases: Array<[File, RegExp]> = [
    [new File(['%PDF-'], 'notes.txt'), /not a PDF/],
    [new File(['%PDF-'], 'notes.pdf', { type: 'text/plain' }), /not a PDF/],
    [new File([], 'empty.pdf'), /empty/],
    [oversized, /25 MiB/],
    [new File(['not a PDF'], 'fake.pdf'), /PDF header/],
  ];
  for (const [file, error] of cases) {
    await expect(validatePdfs([new File(['%PDF-'], 'valid.pdf'), file])).rejects.toThrow(error);
  }
});
