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

  test('rebase adopts untouched fields, preserves edited fields, and reports same-field collisions', () => {
    const baseline = { ...manual, concept: 'Linear algebra', comfort: 'new' as const, note: '' };
    const local = { ...baseline, concept: 'My concept', comfort: 'refresher' as const };
    const incoming = [{ ...baseline, concept: 'Remote concept', comfort: 'comfortable' as const, note: 'Remote note' }];
    const result = mergeRefreshedDrafts([{ draft: local, baseline, isNewAddition: false }], incoming, []);

    expect(result.drafts).toEqual([{ ...incoming[0], concept: 'My concept', comfort: 'refresher' }]);
    expect(result.conflicts).toEqual([`${manual.id}:concept`, `${manual.id}:comfort`]);
    expect(result.uncertainAdditions).toEqual([]);
  });

  test('reconcile a new manual draft only against one exact manual row', () => {
    const temporary: ProficiencyDraft = { ...manual, id: 'manual:temporary', comfort: 'new', note: 'Exact note' };
    const exact: ProficiencyDraft = { ...temporary, id: 'server-id' };
    const reconciled = mergeRefreshedDrafts([{ draft: temporary, baseline: null, isNewAddition: true }], [exact], []);
    expect(reconciled.drafts).toEqual([exact]);
    expect(reconciled.edits).toEqual([]);

    const uncertain = mergeRefreshedDrafts(
      [{ draft: temporary, baseline: null, isNewAddition: true }],
      [{ ...exact, note: 'Different note' }],
      [],
    );
    expect(uncertain.drafts).toHaveLength(2);
    expect(uncertain.uncertainAdditions).toEqual(['manual:temporary']);
  });

  test('matches a submitted manual addition using only the backend trim transformations', () => {
    const temporary: ProficiencyDraft = {
      id: 'manual:temporary',
      concept: ' Linear algebra ',
      comfort: 'new',
      note: ' Personal note ',
      kind: 'manual',
    };
    const saved: ProficiencyDraft = {
      ...temporary,
      id: 'server-entry',
      concept: 'Linear algebra',
      note: 'Personal note',
    };

    const result = mergeRefreshedDrafts([{ draft: temporary, baseline: null, isNewAddition: true }], [saved], []);

    expect(result.drafts).toEqual([saved]);
    expect(result.edits).toEqual([]);
  });

  test('refreshed drafts keep only visible requirement edits', () => {
    const editedVisible = requirementDraft('r1', 'comfortable');
    const hidden = requirementDraft('r2', 'new');
    const incoming = [requirementDraft('r1'), requirementDraft('r3')];
    expect(
      mergeRefreshedDrafts(
        [
          { draft: editedVisible, baseline: requirementDraft('r1'), isNewAddition: false },
          { draft: hidden, baseline: requirementDraft('r2'), isNewAddition: false },
        ],
        incoming,
        ['r1', 'r3'],
      ).drafts,
    ).toEqual([editedVisible, requirementDraft('r3')]);
    expect(
      mergeRefreshedDrafts([{ draft: hidden, baseline: requirementDraft('r2'), isNewAddition: false }], [], []).drafts,
    ).toEqual([]);
  });

  test('clears a converged saved edit so later remote values cannot resurrect stale draft fields', () => {
    const baseline = { ...manual, comfort: 'new' as const, note: 'Old note' };
    const local = { ...baseline, note: 'My local note' };
    const converged = { ...baseline, note: 'My local note' };
    const firstReload = mergeRefreshedDrafts([{ draft: local, baseline, isNewAddition: false }], [converged], []);
    expect(firstReload.edits).toEqual([]);

    const laterRemote = { ...converged, comfort: 'comfortable' as const };
    const secondReload = mergeRefreshedDrafts(firstReload.edits, [laterRemote], []);
    expect(secondReload.drafts).toEqual([laterRemote]);
  });
});
