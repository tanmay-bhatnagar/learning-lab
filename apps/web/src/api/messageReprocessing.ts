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
      return;
    }
    if (!hasProjection) return;

    const visibleIds = response.messages.map((message) => message.id);
    if (visibleIds.some((id) => !id) || new Set(visibleIds).size !== visibleIds.length) {
      context.addIssue({ code: 'custom', message: 'Versioned messages must have unique stable IDs.' });
      return;
    }
    const paths = response.paths ?? [];
    const activePath = paths.find((path) => path.id === response.active_path_id);
    if (
      !activePath ||
      activePath.message_ids.length !== visibleIds.length ||
      activePath.message_ids.some((id, index) => id !== visibleIds[index])
    ) {
      context.addIssue({ code: 'custom', message: 'The visible messages must match the active path.' });
    }
    const pathById = new Map(paths.map((path) => [path.id, path]));
    for (const version of response.versions ?? []) {
      if (!visibleIds.includes(version.question_message_id)) {
        context.addIssue({
          code: 'custom',
          message: 'Version metadata references a question outside the visible path.',
        });
      }
      for (const alternative of version.alternatives) {
        if (!pathById.get(alternative.path_id)?.message_ids.includes(alternative.message_id)) {
          context.addIssue({ code: 'custom', message: 'An answer version does not belong to its declared path.' });
        }
      }
    }
  });

export type MessagesWithVersions = z.infer<typeof messagesWithVersionsSchema>;
