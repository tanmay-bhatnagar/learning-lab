import { describe, expect, test } from 'vitest';
import {
  adaptProficiencyEntries,
  createRequirementDraft,
  hasDuplicateConcept,
  mergeRefreshedDrafts,
  type ProficiencyDraft,
  type RequirementView,
} from '../src/domain/proficiency';

const manual: ProficiencyDraft = { id: 'm1', concept: 'Linear algebra', comfort: 'new', note: '', kind: 'manual' };
const requirementDraft = (requirementId: string, comfort: ProficiencyDraft['comfort'] = ''): ProficiencyDraft => ({
  id: `requirement:${requirementId}`,
  concept: `Concept ${requirementId}`,
  comfort,
  note: '',
  kind: 'requirement',
  requirementId,
});
const requirement: RequirementView = {
  id: 'r1',
  concept: 'Eigenvalues',
  rationale: 'Used in the method.',
  sourceLabel: 'S1',
  topicId: 'topic-a',
  assessmentId: 'assessment-1',
};

describe('proficiency domain', () => {
  test('stored entries adapt to drafts with requirement provenance only for model requirements', () => {
    expect(
      adaptProficiencyEntries([
        { id: 'm1', concept: 'Calculus', comfort: 'comfortable', notes: null, source_kind: 'user_manual' },
        {
          id: 'e2',
          concept: 'Eigenvalues',
          comfort: null,
          notes: 'Revisit',
          source_kind: 'model_requirement',
          topic_id: 'topic-a',
          assessment_id: 'assessment-1',
          requirement_id: 'r1',
        },
      ]),
    ).toEqual([
      { id: 'm1', concept: 'Calculus', comfort: 'comfortable', note: '', kind: 'manual' },
      {
        id: 'e2',
        concept: 'Eigenvalues',
        comfort: '',
        note: 'Revisit',
        kind: 'requirement',
        requirementId: 'r1',
        topicId: 'topic-a',
        assessmentId: 'assessment-1',
      },
    ]);
  });

  test('a requirement draft reuses the saved answer only from the same topic and assessment', () => {
    const saved: ProficiencyDraft = {
      ...requirementDraft('r1', 'refresher'),
      id: 'entry-1',
      note: 'Saved note',
      topicId: 'topic-a',
      assessmentId: 'assessment-1',
    };
    expect(createRequirementDraft(requirement, [saved])).toEqual({
      id: 'entry-1',
      concept: 'Eigenvalues',
      comfort: 'refresher',
      note: 'Saved note',
      kind: 'requirement',
      requirementId: 'r1',
      topicId: 'topic-a',
      assessmentId: 'assessment-1',
    });
    for (const other of [
      { ...saved, topicId: 'topic-b' },
      { ...saved, assessmentId: 'assessment-2' },
    ]) {
      expect(createRequirementDraft(requirement, [other])).toMatchObject({
        id: 'requirement:r1',
        comfort: '',
        note: '',
      });
    }
    const unscoped = createRequirementDraft({ ...requirement, topicId: undefined, assessmentId: undefined }, [saved]);
    expect(unscoped.id).toBe('entry-1');
    expect(unscoped).not.toHaveProperty('topicId');
  });

  test('duplicate concepts compare trimmed, case-folded NFKC text against manual drafts only', () => {
    expect(hasDuplicateConcept('  LINEAR algebra ', [manual])).toBe(true);
    expect(hasDuplicateConcept('ｌｉｎｅａｒ ａｌｇｅｂｒａ', [manual])).toBe(true);
    expect(hasDuplicateConcept('Concept r1', [requirementDraft('r1')])).toBe(false);
    expect(hasDuplicateConcept('   ', [{ ...manual, concept: ' ' }])).toBe(false);
    expect(hasDuplicateConcept('Topology', [manual])).toBe(false);
  });

  test('refreshed drafts keep manual and still-visible requirement edits and add only new ids', () => {
    const editedVisible = requirementDraft('r1', 'comfortable');
    const hidden = requirementDraft('r2', 'new');
    const incoming = [requirementDraft('r1'), requirementDraft('r3'), { ...manual, comfort: '' as const }];
    expect(mergeRefreshedDrafts([manual, editedVisible, hidden], incoming, ['r1', 'r3'])).toEqual([
      manual,
      editedVisible,
      requirementDraft('r3'),
    ]);
    expect(mergeRefreshedDrafts([hidden], [], [])).toEqual([]);
  });
});
