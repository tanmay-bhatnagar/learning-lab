export type ComfortLevel = 'comfortable' | 'refresher' | 'new' | 'unsure';
export type ComfortAnswer = ComfortLevel | '';

export type ProficiencyDraft = {
  id: string;
  concept: string;
  comfort: ComfortAnswer;
  note: string;
  kind: 'requirement' | 'manual';
  requirementId?: string;
  topicId?: string;
  assessmentId?: string;
};

export type RequirementView = {
  id: string;
  concept: string;
  rationale: string;
  sourceLabel: string;
  topicId?: string;
  assessmentId?: string;
};

export type ProficiencyEntryView = ProficiencyDraft;

export type ProficiencyDraftEdit = {
  draft: ProficiencyDraft;
  baseline: ProficiencyDraft | null;
  isNewAddition: boolean;
};

export type RefreshedDrafts = {
  edits: ProficiencyDraftEdit[];
  drafts: ProficiencyDraft[];
  conflicts: string[];
  uncertainAdditions: string[];
};

type StoredProficiencyEntryCommon = {
  id: string;
  concept: string;
  notes?: string | null;
};

export type StoredProficiencyEntryView =
  | (StoredProficiencyEntryCommon & {
      comfort: ComfortLevel;
      source_kind: 'user_manual';
    })
  | (StoredProficiencyEntryCommon & {
      comfort: ComfortLevel | null;
      source_kind: 'model_requirement';
      topic_id: string;
      assessment_id: string;
      requirement_id: string;
    });

export type CvView = {
  id: string;
  originalName: string;
  originalUrl: string;
  status: 'ready' | 'processing' | 'error' | 'revoked';
  extractedText: string;
  extractionDiagnostics: string[];
};

export function adaptProficiencyEntries(entries: StoredProficiencyEntryView[]): ProficiencyEntryView[] {
  return entries.map((entry) => ({
    id: entry.id,
    concept: entry.concept,
    comfort: entry.comfort ?? '',
    note: entry.notes ?? '',
    kind: entry.source_kind === 'user_manual' ? 'manual' : 'requirement',
    ...(entry.source_kind === 'model_requirement'
      ? {
          requirementId: entry.requirement_id,
          topicId: entry.topic_id,
          assessmentId: entry.assessment_id,
        }
      : {}),
  }));
}

export function createRequirementDraft(
  requirement: RequirementView,
  entries: ProficiencyEntryView[],
): ProficiencyDraft {
  const saved = entries.find(
    (entry) =>
      entry.requirementId === requirement.id &&
      (!requirement.topicId || entry.topicId === requirement.topicId) &&
      (!requirement.assessmentId || entry.assessmentId === requirement.assessmentId),
  );
  return {
    id: saved?.id ?? `requirement:${requirement.id}`,
    concept: requirement.concept,
    comfort: saved?.comfort ?? '',
    note: saved?.note ?? '',
    kind: 'requirement',
    requirementId: requirement.id,
    ...(requirement.topicId ? { topicId: requirement.topicId } : {}),
    ...(requirement.assessmentId ? { assessmentId: requirement.assessmentId } : {}),
  };
}

export function hasDuplicateConcept(concept: string, drafts: ProficiencyDraft[]): boolean {
  const normalized = concept.trim().normalize('NFKC').toLocaleLowerCase();
  return (
    !!normalized &&
    drafts.some(
      (draft) => draft.kind === 'manual' && draft.concept.trim().normalize('NFKC').toLocaleLowerCase() === normalized,
    )
  );
}

export function mergeRefreshedDrafts(
  current: ProficiencyDraftEdit[],
  incoming: ProficiencyDraft[],
  requirementIds: string[],
): RefreshedDrafts {
  const visibleRequirements = new Set(requirementIds);
  const retained = current.filter(
    ({ draft }) => draft.kind === 'manual' || (!!draft.requirementId && visibleRequirements.has(draft.requirementId)),
  );
  const incomingById = new Map(incoming.map((draft) => [draft.id, draft]));
  const reconciled: ProficiencyDraftEdit[] = [];
  const conflicts: string[] = [];
  const uncertainAdditions: string[] = [];

  for (const edit of retained) {
    const { draft, baseline } = edit;
    if (edit.isNewAddition) {
      const submittedConcept = draft.concept.trim();
      const submittedNote = draft.note.trim();
      const exactMatches = incoming.filter(
        (candidate) =>
          candidate.kind === 'manual' &&
          candidate.concept === submittedConcept &&
          candidate.comfort === draft.comfort &&
          candidate.note === submittedNote,
      );
      if (exactMatches.length === 1) continue;
      if (
        exactMatches.length > 1 ||
        incoming.some((candidate) => candidate.kind === 'manual' && candidate.concept === submittedConcept)
      ) {
        uncertainAdditions.push(draft.id);
      }
      reconciled.push(edit);
      continue;
    }

    const saved = incomingById.get(draft.id);
    if (!saved) {
      reconciled.push(edit);
      conflicts.push(draft.id);
      continue;
    }
    const baselineForSavedRow = baseline ?? saved;

    const conceptDirty = draft.concept !== baselineForSavedRow.concept && draft.concept !== saved.concept;
    const comfortDirty = draft.comfort !== baselineForSavedRow.comfort && draft.comfort !== saved.comfort;
    const noteDirty = draft.note !== baselineForSavedRow.note && draft.note !== saved.note;
    const merged: ProficiencyDraft = {
      ...saved,
      concept: draft.concept !== baselineForSavedRow.concept ? draft.concept : saved.concept,
      comfort: draft.comfort !== baselineForSavedRow.comfort ? draft.comfort : saved.comfort,
      note: draft.note !== baselineForSavedRow.note ? draft.note : saved.note,
    };
    const nextBaseline: ProficiencyDraft = {
      ...baselineForSavedRow,
      concept: draft.concept !== baselineForSavedRow.concept ? baselineForSavedRow.concept : saved.concept,
      comfort: draft.comfort !== baselineForSavedRow.comfort ? baselineForSavedRow.comfort : saved.comfort,
      note: draft.note !== baselineForSavedRow.note ? baselineForSavedRow.note : saved.note,
    };
    if (
      draft.concept !== baselineForSavedRow.concept &&
      saved.concept !== baselineForSavedRow.concept &&
      draft.concept !== saved.concept
    ) {
      conflicts.push(`${draft.id}:concept`);
    }
    if (
      draft.comfort !== baselineForSavedRow.comfort &&
      saved.comfort !== baselineForSavedRow.comfort &&
      draft.comfort !== saved.comfort
    ) {
      conflicts.push(`${draft.id}:comfort`);
    }
    if (
      draft.note !== baselineForSavedRow.note &&
      saved.note !== baselineForSavedRow.note &&
      draft.note !== saved.note
    ) {
      conflicts.push(`${draft.id}:note`);
    }
    if (!conceptDirty && !comfortDirty && !noteDirty) continue;
    reconciled.push({
      draft: merged,
      baseline: nextBaseline,
      isNewAddition: false,
    });
  }

  const reconciledById = new Map(reconciled.map(({ draft }) => [draft.id, draft]));
  const incomingIds = new Set(incoming.map(({ id }) => id));
  const drafts = [
    ...incoming.map((draft) => reconciledById.get(draft.id) ?? draft),
    ...reconciled.filter(({ draft }) => !incomingIds.has(draft.id)).map(({ draft }) => draft),
  ];
  return { edits: reconciled, drafts, conflicts, uncertainAdditions };
}

export function sameProficiencyDrafts(left: ProficiencyDraft[], right: ProficiencyDraft[]): boolean {
  return (
    left.length === right.length &&
    left.every((draft, index) => {
      const other = right[index];
      return other !== undefined && sameProficiencyDraft(draft, other);
    })
  );
}

function sameProficiencyDraft(left: ProficiencyDraft, right: ProficiencyDraft): boolean {
  return (
    left.id === right.id &&
    left.concept === right.concept &&
    left.comfort === right.comfort &&
    left.note === right.note &&
    left.kind === right.kind &&
    left.requirementId === right.requirementId &&
    left.topicId === right.topicId &&
    left.assessmentId === right.assessmentId
  );
}
