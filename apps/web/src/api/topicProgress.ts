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
  })
  .strict()
  .refine((input) => input.end_index > input.start_index, {
    path: ['end_index'],
    message: 'The selected message range must not be empty.',
  });
export type TopicProgressDraftInput = z.infer<typeof topicProgressDraftInputSchema>;

export const topicProgressDraftSchema = z
  .object({
    revision: z.number().int().nonnegative(),
    progress: progressTextSchema,
    start_index: z.number().int().nonnegative(),
    end_index: z.number().int().positive(),
  })
  .strict();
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
  return draft;
}
