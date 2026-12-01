import { useCallback, useState } from 'react';
import {
  mergeRefreshedDrafts,
  sameProficiencyDrafts,
  type ProficiencyDraft,
  type ProficiencyDraftEdit,
} from '../domain/proficiency';

type UseProficiencyDraftsResult = {
  drafts: ProficiencyDraft[];
  conflicts: string[];
  uncertainAdditions: string[];
  newAdditionIds: Set<string>;
  update: (id: string, update: Partial<ProficiencyDraft>) => void;
  add: (draft: ProficiencyDraft) => void;
  discard: (id: string) => void;
  clear: () => void;
};

export function useProficiencyDrafts(
  incoming: ProficiencyDraft[],
  requirementIds: string[],
): UseProficiencyDraftsResult {
  const [draftEdits, setDraftEdits] = useState<ProficiencyDraftEdit[]>([]);
  const [incomingSnapshot, setIncomingSnapshot] = useState({ drafts: incoming, requirementIds });
  if (
    !sameProficiencyDrafts(incomingSnapshot.drafts, incoming) ||
    incomingSnapshot.requirementIds.length !== requirementIds.length ||
    incomingSnapshot.requirementIds.some((id, index) => id !== requirementIds[index])
  ) {
    setIncomingSnapshot({ drafts: incoming, requirementIds });
    setDraftEdits((current) => mergeRefreshedDrafts(current, incoming, requirementIds).edits);
  }

  const refreshed = mergeRefreshedDrafts(draftEdits, incoming, requirementIds);

  const update = useCallback(
    (id: string, changes: Partial<ProficiencyDraft>) => {
      setDraftEdits((current) => {
        const latest = mergeRefreshedDrafts(current, incoming, requirementIds);
        const existing = latest.edits.find((edit) => edit.draft.id === id);
        const source = existing?.draft ?? latest.drafts.find((draft) => draft.id === id);
        if (!source) return current;
        const baseline = existing?.isNewAddition ? null : (existing?.baseline ?? { ...source });
        const updated = [
          ...latest.edits.filter((edit) => edit.draft.id !== id),
          { draft: { ...source, ...changes }, baseline, isNewAddition: existing?.isNewAddition ?? false },
        ];
        return mergeRefreshedDrafts(updated, incoming, requirementIds).edits;
      });
    },
    [incoming, requirementIds],
  );

  const add = useCallback(
    (draft: ProficiencyDraft) => {
      setDraftEdits((current) => [
        ...mergeRefreshedDrafts(current, incoming, requirementIds).edits,
        { draft, baseline: null, isNewAddition: true },
      ]);
    },
    [incoming, requirementIds],
  );

  const discard = useCallback((id: string) => {
    setDraftEdits((current) => current.filter((edit) => edit.draft.id !== id));
  }, []);

  const clear = useCallback(() => setDraftEdits([]), []);

  return {
    drafts: refreshed.drafts,
    conflicts: refreshed.conflicts,
    uncertainAdditions: refreshed.uncertainAdditions,
    newAdditionIds: new Set(refreshed.edits.filter((edit) => edit.isNewAddition).map((edit) => edit.draft.id)),
    update,
    add,
    discard,
    clear,
  };
}
