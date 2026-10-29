import { z } from 'zod';
import { json, readErrorDetail, streamResponse } from './client';
import { parsePayload, type StreamEvent } from './types';

export const reprocessRequestSchema = z.strictObject({
  request_id: z.uuid(),
  target_message_id: z.uuid(),
  path_id: z.uuid(),
  session_revision: z.string().regex(/^[0-9a-f]{64}$/),
  question: z.string(),
  file_ids: z.array(z.string()),
  model: z.string(),
  think: z.union([z.boolean(), z.string()]).nullish(),
  context_limit: z.number().int(),
  extra_search: z.boolean(),
});
export type ReprocessRequest = z.infer<typeof reprocessRequestSchema>;

export const alreadyAcceptedReprocessSchema = z.strictObject({
  already_accepted: z.literal(true),
  operation_id: z.uuid(),
  status: z.enum(['running', 'completed', 'incomplete', 'interrupted']),
});
export type AlreadyAcceptedReprocess = z.infer<typeof alreadyAcceptedReprocessSchema>;
export type ReprocessResult = AlreadyAcceptedReprocess | { already_accepted: false };

export async function reprocessChat(
  path: string,
  request: ReprocessRequest,
  signal: AbortSignal,
  onEvent: (event: StreamEvent) => void,
  onAccepted: () => void = () => {},
): Promise<ReprocessResult> {
  const body = parsePayload(reprocessRequestSchema, request, 'reprocess request');
  const response = await fetch(`/api${path}`, { ...json(body), signal });
  if (!response.ok) {
    throw new Error(await readErrorDetail(response, `Chat failed (${response.status})`));
  }

  if (response.headers.get('content-type')?.toLowerCase().includes('application/json')) {
    let payload: unknown;
    try {
      payload = await response.json();
    } catch (error) {
      // Replace implementation-specific JSON parser errors with a stable protocol message.
      throw new Error('Invalid reprocess response: body is not JSON', { cause: error });
    }
    const result = parsePayload(alreadyAcceptedReprocessSchema, payload, 'reprocess response');
    onAccepted();
    return result;
  }

  if (!response.body) throw new Error('The server returned no response stream.');
  await streamResponse(response, onEvent, onAccepted);
  return { already_accepted: false };
}
