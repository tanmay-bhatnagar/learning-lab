import type { MessagesWithVersions } from '../api/messageReprocessing';
import type { Message, StreamEvent } from '../api/types';
import { applyStreamEvent } from './chatStream';

export type MessageVersioning = {
  session_revision: NonNullable<MessagesWithVersions['session_revision']>;
  active_path_id: NonNullable<MessagesWithVersions['active_path_id']>;
  paths: NonNullable<MessagesWithVersions['paths']>;
  versions: NonNullable<MessagesWithVersions['versions']>;
} | null;

export function isReprocessableQuestion(
  message: Message,
  versioning: MessageVersioning,
): message is Message & { id: string } {
  if (!versioning || message.role !== 'user' || !message.id || message.summary_import || message.prerequisite_import)
    return false;
  const activePath = versioning.paths.find((path) => path.id === versioning.active_path_id);
  return activePath?.message_ids.includes(message.id) ?? false;
}

export function candidatePreview(events: StreamEvent[]): Pick<Message, 'content' | 'thinking'> {
  const [message] = events.reduce<Message[]>(
    (current, event) => applyStreamEvent(current, event),
    [{ role: 'assistant', content: '', thinking: '' }],
  );
  return { content: message.content, thinking: message.thinking };
}
