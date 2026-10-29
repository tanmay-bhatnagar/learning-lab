import { z } from 'zod';
import { contextSchema, messageSchema } from './types';

const originSchema = z.strictObject({
  path_id: z.uuid(),
  question_message_id: z.uuid(),
});

export const messagePathSchema = z.strictObject({
  id: z.uuid(),
  message_ids: z.array(z.uuid()),
  origin: originSchema.optional(),
});

export const messageVersionAlternativeSchema = z.strictObject({
  message_id: z.uuid(),
  path_id: z.uuid(),
  status: z.enum(['saved', 'running', 'completed', 'incomplete', 'interrupted']),
  selected: z.boolean(),
});

export const messageVersionsSchema = z.strictObject({
  question_message_id: z.uuid(),
  alternatives: z.array(messageVersionAlternativeSchema),
});

export const messagesWithVersionsSchema = z
  .looseObject({
    messages: z.array(messageSchema),
    context: contextSchema.nullish(),
    session_revision: z
      .string()
      .regex(/^[0-9a-f]{64}$/)
      .optional(),
    active_path_id: z.uuid().optional(),
    paths: z.array(messagePathSchema).optional(),
    versions: z.array(messageVersionsSchema).optional(),
  })
  .superRefine((response, context) => {
    const projectionFields = [response.session_revision, response.active_path_id, response.paths, response.versions];
    const hasProjection = projectionFields.some((value) => value !== undefined);
    if (hasProjection && projectionFields.some((value) => value === undefined)) {
      context.addIssue({ code: 'custom', message: 'Versioned history metadata must be complete.' });
    }
  });

export type MessagesWithVersions = z.infer<typeof messagesWithVersionsSchema>;
