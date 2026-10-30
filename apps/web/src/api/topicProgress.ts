import { z } from 'zod';
import { api, json } from './client';
import { topicProgressDraftPath, topicProgressPath } from './urls';

export const MAX_TOPIC_PROGRESS_BYTES = 16_384;

const progressTextSchema = z
  .string()
  .refine((text) => new TextEncoder().encode(text).byteLength <= MAX_TOPIC_PROGRESS_BYTES, {
    message: `Progress must be at most ${MAX_TOPIC_PROGRESS_BYTES} UTF-8 bytes.`,
  });

export const topicProgressSchema = z
  .object({
    version: z.literal(1),
    revision: z.number().int().nonnegative(),
    updated_at: z.string().datetime({ offset: true }).nullable(),
    progress: progressTextSchema,
  })
  .strict();
export type TopicProgress = z.infer<typeof topicProgressSchema>;

export const topicProgressUpdateSchema = z
  .object({
    expected_revision: z.number().int().nonnegative(),
    progress: progressTextSchema,
  })
  .strict();
export type TopicProgressUpdate = z.infer<typeof topicProgressUpdateSchema>;

export const topicProgressDraftInputSchema = z
  .object({
    conversation_id: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,79}$/),
    expected_revision: z.number().int().nonnegative(),
    start_index: z.number().int().nonnegative(),
    end_index: z.number().int().positive(),
    model: z.string().min(1).max(200),
    context_limit: z.number().int().min(1024).max(32768),
    think: z.union([z.boolean(), z.enum(['low', 'medium', 'high'])]).nullable(),
    path_id: z.uuid().optional(),
    session_revision: z
      .string()
      .regex(/^[0-9a-f]{64}$/)
      .optional(),
    message_ids: z.array(z.uuid()).min(1).optional(),
  })
  .strict()
  .superRefine((input, context) => {
    if (input.end_index <= input.start_index) {
      context.addIssue({
        code: 'custom',
        path: ['end_index'],
        message: 'The selected message range must not be empty.',
      });
    }
    const selection = [input.path_id, input.session_revision, input.message_ids];
    const hasSelection = selection.some((value) => value !== undefined);
    if (hasSelection && selection.some((value) => value === undefined)) {
      context.addIssue({
        code: 'custom',
        message: 'A selected progress range requires its path, session revision, and message IDs.',
      });
    }
  });
export type TopicProgressDraftInput = z.infer<typeof topicProgressDraftInputSchema>;

export const topicProgressDraftSchema = z
  .object({
    revision: z.number().int().nonnegative(),
    progress: progressTextSchema,
    start_index: z.number().int().nonnegative(),
    end_index: z.number().int().positive(),
    path_id: z.uuid().optional(),
    session_revision: z
      .string()
      .regex(/^[0-9a-f]{64}$/)
      .optional(),
    message_ids: z.array(z.uuid()).min(1).optional(),
  })
  .strict()
  .superRefine((draft, context) => {
    const selection = [draft.path_id, draft.session_revision, draft.message_ids];
    const hasSelection = selection.some((value) => value !== undefined);
    if (hasSelection && selection.some((value) => value === undefined)) {
      context.addIssue({
        code: 'custom',
        message: 'A selected progress draft must echo its complete path selection.',
      });
    }
  });
export type TopicProgressDraft = z.infer<typeof topicProgressDraftSchema>;

export function getTopicProgress(topicId: string, signal?: AbortSignal): Promise<TopicProgress> {
  return api(topicProgressPath(topicId), topicProgressSchema, signal ? { signal } : {});
}

export async function saveTopicProgress(
  topicId: string,
  input: TopicProgressUpdate,
  signal?: AbortSignal,
): Promise<TopicProgress> {
  const checked = topicProgressUpdateSchema.parse(input);
  return api(topicProgressPath(topicId), topicProgressSchema, {
    ...json(checked, 'PUT'),
    ...(signal ? { signal } : {}),
  });
}

export async function draftTopicProgress(
  topicId: string,
  input: TopicProgressDraftInput,
  signal?: AbortSignal,
): Promise<TopicProgressDraft> {
  const checked = topicProgressDraftInputSchema.parse(input);
  const draft = await api(topicProgressDraftPath(topicId), topicProgressDraftSchema, {
    ...json(checked),
    ...(signal ? { signal } : {}),
  });
  if (
    draft.revision !== checked.expected_revision ||
    draft.start_index !== checked.start_index ||
    draft.end_index !== checked.end_index
  ) {
    throw new Error(
      'The progress draft does not match its selected history range and saved revision. Reload and retry.',
    );
  }
  const hasSelection = checked.path_id !== undefined;
  if (
    hasSelection !== (draft.path_id !== undefined) ||
    (hasSelection &&
      (draft.path_id !== checked.path_id ||
        draft.session_revision !== checked.session_revision ||
        JSON.stringify(draft.message_ids) !== JSON.stringify(checked.message_ids)))
  ) {
    throw new Error(
      'The progress draft does not match its selected history range and saved revision. Reload and retry.',
    );
  }
  return draft;
}
