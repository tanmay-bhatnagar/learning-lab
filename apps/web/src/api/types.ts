import { z } from 'zod';

// Schemas accept every shape the backend writes, including older stored records.
// Python writes absent values as null, so optional fields are nullish.

export const fileStatusSchema = z.union([z.enum(['processing', 'ready', 'error']), z.string()]);
export type FileStatus = z.infer<typeof fileStatusSchema>;

export const indexStatusSchema = z.union([z.enum(['ready', 'error', 'not_indexed']), z.string()]);
export type IndexStatus = z.infer<typeof indexStatusSchema>;

export const extractionDiagnosticStatusSchema = z.enum(['confirmed_failure', 'suspected_limitation', 'unassessed']);
export type ExtractionDiagnosticStatus = z.infer<typeof extractionDiagnosticStatusSchema>;

export const retrievalTraceModeSchema = z.enum(['keyword', 'hybrid', 'fallback', 'none']);
export type RetrievalTraceMode = z.infer<typeof retrievalTraceModeSchema>;

export const thinkingTypeSchema = z.enum(['none', 'toggle', 'always', 'levels']);

export const traceComponentSchema = z.looseObject({
  rank: z.number().nullable(),
  score: z.number().nullable(),
  cosine: z.number().nullish(),
});
export type TraceComponent = z.infer<typeof traceComponentSchema>;

export const topicSchema = z.looseObject({
  id: z.string(),
  name: z.string(),
  learning_goal: z.string().nullish(),
});
export type Topic = z.infer<typeof topicSchema>;

export const topicsResponseSchema = z.looseObject({
  topics: z.array(topicSchema),
});

export const labAssetSchema = z.looseObject({
  id: z.string(),
  name: z.string(),
  kind: z.string(),
  page: z.number().nullish(),
  caption: z.string().nullish(),
  bbox: z.unknown().nullish(),
  doc_ref: z.string().nullish(),
});
export type LabAsset = z.infer<typeof labAssetSchema>;

export const extractionDiagnosticsSchema = z.looseObject({
  status: extractionDiagnosticStatusSchema,
  note: z.string(),
  findings: z.array(z.string()),
});

export const labFileSchema = z.looseObject({
  id: z.string(),
  name: z.string(),
  status: fileStatusSchema,
  parser: z.string(),
  markdown_name: z.string().nullish(),
  docling_name: z.string().nullish(),
  chunks_name: z.string().nullish(),
  parse_name: z.string().nullish(),
  index_status: indexStatusSchema.nullish(),
  index_mode: z.string().nullish(),
  asset_count: z.number().nullish(),
  page_count: z.number().nullish(),
  assets: z.array(labAssetSchema).nullish(),
  warnings: z.array(z.string()).nullish(),
  extraction_diagnostics: extractionDiagnosticsSchema.nullish(),
  error: z.string().nullish(),
  interrupted: z.boolean().nullish(),
});
export type LabFile = z.infer<typeof labFileSchema>;

export const filesResponseSchema = z.looseObject({
  files: z.array(labFileSchema),
});

export const fileChunkSchema = z.looseObject({
  chunk_id: z.string().nullish(),
  index: z.number().nullish(),
  text: z.string().nullish(),
  contextualized_text: z.string().nullish(),
  headings: z.array(z.string()).nullish(),
  pages: z.array(z.number()).nullish(),
  bboxes: z.array(z.unknown()).nullish(),
  asset_names: z.array(z.string()).nullish(),
  kind: z.string().nullish(),
});
export type FileChunk = z.infer<typeof fileChunkSchema>;

export const fileChunksResponseSchema = z.looseObject({
  chunks: z.array(fileChunkSchema),
});

export const retrievalTraceHitSchema = z.looseObject({
  chunk_id: z.string(),
  file_id: z.string(),
  file_name: z.string(),
  chunk_index: z.number(),
  text: z.string(),
  headings: z.array(z.string()),
  pages: z.array(z.number()),
  bboxes: z.array(z.unknown()),
  asset_ids: z.array(z.string()),
  trace: z.looseObject({
    keyword: traceComponentSchema,
    embedding: traceComponentSchema,
    fusion: traceComponentSchema,
  }),
});
export type RetrievalTraceHit = z.infer<typeof retrievalTraceHitSchema>;

export const retrievalTraceResponseSchema = z.looseObject({
  query: z.string(),
  hits: z.array(retrievalTraceHitSchema),
  mode: retrievalTraceModeSchema,
  warning: z.string().nullish(),
});
export type RetrievalTraceResponse = z.infer<typeof retrievalTraceResponseSchema>;

export const retrievalTraceRequestSchema = z.looseObject({
  query: z.string(),
  file_ids: z.array(z.string()),
  top_k: z.number(),
});
export type RetrievalTraceRequest = z.infer<typeof retrievalTraceRequestSchema>;

export const citationSchema = z.looseObject({
  chunk_id: z.string(),
  file_id: z.string(),
  file_name: z.string(),
  headings: z.array(z.string()),
  pages: z.array(z.number()),
  bboxes: z.array(z.unknown()),
  assets: z.array(z.string()),
  text: z.string().nullish(),
  chunk_index: z.number().nullish(),
  source_label: z.string().nullish(),
});
export type Citation = z.infer<typeof citationSchema>;

export const evidenceSearchMetadataSchema = z
  .object({
    schema_version: z.literal(1),
    requested: z.literal(true),
    action: z.enum(['answer', 'search_selected', 'invalid']).nullable(),
    outcome: z.enum(['in_progress', 'direct_answer', 'searched', 'invalid_action_fallback', 'error', 'cancelled']),
    generation_count: z.number().int().nonnegative(),
    lookup_count: z.number().int().nonnegative(),
    initial_available_chunk_ids: z.array(z.string()),
    initial_chunk_ids: z.array(z.string()),
    returned_chunk_ids: z.array(z.string()),
    new_chunk_ids: z.array(z.string()),
    retained_new_chunk_ids: z.array(z.string()),
    final_chunk_ids: z.array(z.string()),
    declared_source_labels: z.array(z.string()),
    search_mode: retrievalTraceModeSchema.nullable(),
    search_warning: z.string().nullable(),
    warning: z.string().nullable(),
  })
  .strict();
export type EvidenceSearchMetadata = z.infer<typeof evidenceSearchMetadataSchema>;

export const messageRetrievalSchema = z.looseObject({
  tool_transport: z.enum(['native', 'structured']).nullish(),
  inline_source_labels: z.array(z.string()).nullish(),
  mode: retrievalTraceModeSchema,
  warning: z.string().nullish(),
  citations: z.array(citationSchema),
  evidence_search: evidenceSearchMetadataSchema.nullish(),
});
export type MessageRetrieval = z.infer<typeof messageRetrievalSchema>;

export const summaryImportMetadataSchema = z.object({
  schema_version: z.literal(1),
  import_id: z.string().regex(/^[0-9a-f]{64}$/),
  file_id: z.string().min(1),
  revision: z.string().regex(/^[0-9a-f]{64}$/),
  section_id: z.string().min(1),
  summary_id: z.string().min(1),
  section_title: z.string(),
  model: z.string().min(1),
  summary_created_at: z.string(),
  imported_at: z.string(),
  sources: z.array(
    z.object({
      label: z.string().regex(/^S[1-9][0-9]*$/),
      unit_id: z.string().min(1),
      source_refs: z.array(z.string()).min(1),
      pages: z.array(z.number().int().positive()),
    }),
  ),
});
export type SummaryImportMetadata = z.infer<typeof summaryImportMetadataSchema>;

export const prerequisiteImportMetadataSchema = z
  .object({
    schema_version: z.literal(1),
    import_id: z.string().regex(/^[0-9a-f]{64}$/),
    conversation_id: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,79}$/),
    topic_id: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,79}$/),
    file_id: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,79}$/),
    assessment_id: z.string().min(1).max(100),
    map_revision: z.string().regex(/^[0-9a-f]{64}$/),
    section_id: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,79}$/),
    section_title: z.string().min(1).max(1000),
    goal: z.string().max(2000),
    model: z.string().min(1).max(200),
    assessment_finished_at: z.string().datetime({ offset: true }),
    imported_at: z.string().datetime({ offset: true }),
    sources: z
      .array(
        z
          .object({
            label: z.string().regex(/^S[1-9][0-9]*$/),
            unit_id: z.string().min(1),
            source_refs: z.array(z.string().min(1)).min(1),
            pages: z.array(z.number().int().positive()),
          })
          .strict(),
      )
      .min(1),
    content_sha256: z.string().regex(/^[0-9a-f]{64}$/),
  })
  .strict();
export type PrerequisiteImportMetadata = z.infer<typeof prerequisiteImportMetadataSchema>;

export const chatOperationSchema = z.object({
  schema_version: z.literal(1),
  operation_id: z.uuid(),
  turn_id: z.uuid(),
  status: z.enum(['running', 'completed', 'incomplete', 'interrupted']),
  recovery_warning: z.enum(['missing_trace', 'conflicting_trace', 'trace_unavailable']).nullish(),
  path_id: z.uuid().nullish(),
  reprocessing: z
    .object({
      request_id: z.uuid(),
      payload_sha256: z.string().regex(/^[0-9a-f]{64}$/),
      origin_message_id: z.uuid(),
      origin_path_id: z.uuid(),
      candidate_path_id: z.uuid(),
    })
    .nullish(),
});
export type ChatOperation = z.infer<typeof chatOperationSchema>;

export const messageSchema = z.looseObject({
  id: z.uuid().nullish(),
  role: z.string(),
  content: z.string(),
  file_ids: z.array(z.string()).nullish(),
  thinking: z.string().nullish(),
  model: z.string().nullish(),
  incomplete: z.boolean().nullish(),
  retrieval: messageRetrievalSchema.nullish(),
  chat_operation: chatOperationSchema.nullish(),
  operation_id: z.uuid().nullish(),
  turn_id: z.uuid().nullish(),
  summary_import: summaryImportMetadataSchema.nullish(),
  prerequisite_import: prerequisiteImportMetadataSchema.nullish(),
});
export type Message = z.infer<typeof messageSchema>;

export const contextSchema = z.looseObject({
  used: z.number().nullish(),
  limit: z.number().nullish(),
  estimated: z.boolean().nullish(),
  truncated_messages: z.number().nullish(),
});
export type Context = z.infer<typeof contextSchema>;

export const messagesResponseSchema = z.looseObject({
  messages: z.array(messageSchema),
  context: contextSchema.nullish(),
});

export const conversationSchema = z.looseObject({ id: z.string(), title: z.string() });
export type Conversation = z.infer<typeof conversationSchema>;
export const conversationsResponseSchema = z.looseObject({ conversations: z.array(conversationSchema) });
export const selectedFilesSchema = z.array(z.string());

export const modelSchema = z.looseObject({
  id: z.string(),
  name: z.string(),
  display_name: z.string().nullish(),
  max_context_length: z.number().nullish(),
  size_bytes: z.number().nullish(),
  quantization: z.string().nullish(),
  parameter_size: z.string().nullish(),
  vision: z.boolean().nullish(),
  tools: z.boolean().nullish(),
  thinking: z.looseObject({
    type: thinkingTypeSchema,
    levels: z.array(z.string()).nullish(),
  }),
});
export type Model = z.infer<typeof modelSchema>;

export const modelsResponseSchema = z.looseObject({
  models: z.array(modelSchema),
  error: z.string().nullish(),
});

export const settingsSchema = z.looseObject({
  model: z.string(),
  context_limit: z.number(),
  parser: z.string(),
  embedding_model: z.string(),
  retrieval_top_k: z.number(),
});
export type Settings = z.infer<typeof settingsSchema>;

export const learningGoalResponseSchema = z.looseObject({
  learning_goal: z.string(),
});

export const markdownResponseSchema = z.looseObject({
  markdown: z.string(),
});

export const streamEventSchema = z.discriminatedUnion('type', [
  z.looseObject({ type: z.literal('thinking'), text: z.string().nullish() }),
  z.looseObject({ type: z.literal('token'), text: z.string().nullish() }),
  z.looseObject({
    type: z.literal('evidence_status'),
    stage: z.enum(['deciding', 'searching', 'answering']),
    warning: z.string().nullish(),
  }),
  z.looseObject({
    type: z.literal('done'),
    context: contextSchema.nullish(),
    retrieval: messageRetrievalSchema.nullish(),
    model: z.string().nullish(),
  }),
  z.looseObject({ type: z.literal('error'), message: z.string().nullish() }),
]);
export type StreamEvent = z.infer<typeof streamEventSchema>;

export const thinkingPrefsSchema = z.record(z.string(), z.union([z.boolean(), z.string()]));
export type ThinkingPrefs = z.infer<typeof thinkingPrefsSchema>;

export function formatParseError(label: string, error: z.ZodError): string {
  const detail = error.issues.map((issue) => issue.message).join('; ');
  return `Invalid ${label}: ${detail}`;
}

export function parsePayload<T>(schema: z.ZodType<T>, body: unknown, label: string): T {
  const result = schema.safeParse(body);
  if (!result.success) throw new Error(formatParseError(label, result.error));
  return result.data;
}
