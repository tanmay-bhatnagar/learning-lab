import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, test, vi } from 'vitest';
import { MyProficiencyPanel } from '../src/components/MyProficiencyPanel';
import type { MyProficiencyPanelProps } from '../src/components/MyProficiencyPanel';
import { prerequisiteStateSchema } from '../src/api/prerequisites';
import actual from './fixtures/prerequisites-api-contract.json';
import { adaptProficiencyEntries, createRequirementDraft, hasDuplicateConcept } from '../src/domain/proficiency';

const baseProps: MyProficiencyPanelProps = {
  requirements: [],
  entries: [],
  cvs: [],
  selectedCvId: '',
  activeConversationId: '',
  includeCv: false,
  busy: false,
  saving: false,
  error: '',
  notice: '',
  preferencesAvailable: true,
  refreshing: false,
  onSave: vi.fn(),
  onUploadCv: vi.fn(async () => undefined),
  onRefresh: vi.fn(),
  onSelectCv: vi.fn(),
  onRevokeCv: vi.fn(),
  onIncludeCvChange: vi.fn(),
};

function uploadInput() {
  return screen.getByLabelText('Upload your CV') as HTMLInputElement;
}

describe('My proficiency panel', () => {
  test.each([
    { error: 'CV extraction integrity failed.', proficiencyError: '', enabled: true },
    { error: '', proficiencyError: 'Proficiency data could not be loaded.', enabled: false },
  ])(
    'blocks historical answers only for proficiency data failures: $enabled',
    ({ error, proficiencyError, enabled }) => {
      const assessment = prerequisiteStateSchema.parse(actual).assessments[0];
      render(
        <MyProficiencyPanel
          {...baseProps}
          error={error}
          proficiencyError={proficiencyError}
          focusedAssessment={assessment}
          entries={assessment.requirements.map((item) => ({
            id: item.requirement_id,
            concept: item.concept,
            comfort: '',
            note: '',
            kind: 'requirement',
            topicId: assessment.topic_id,
            assessmentId: assessment.assessment_id,
            requirementId: item.requirement_id,
          }))}
        />,
      );
      const answer = screen.getByRole('combobox', { name: `Your comfort with ${assessment.requirements[0].concept}` });
      if (enabled) expect(answer).toBeEnabled();
      else expect(answer).toBeDisabled();
      expect(screen.getAllByText(error || proficiencyError).length).toBeGreaterThan(0);
    },
  );

  test('allows adding and explicitly saving a manual skill without a CV', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    render(<MyProficiencyPanel {...baseProps} onSave={onSave} />);

    await user.type(screen.getByRole('textbox', { name: 'Add a skill or concept' }), 'Basic Python');
    await user.click(screen.getByRole('button', { name: 'Add skill' }));
    const skill = screen.getByRole('group', { name: 'Basic Python' });
    await user.selectOptions(within(skill).getByLabelText('Your comfort with Basic Python'), 'new');
    await user.type(within(skill).getByLabelText('Notes for Basic Python'), 'I have not used it yet.');

    expect(onSave).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Save proficiency' }));
    expect(onSave).toHaveBeenCalledWith([
      expect.objectContaining({ concept: 'Basic Python', comfort: 'new', note: 'I have not used it yet.' }),
    ]);
  });

  test('reconciles a saved manual draft with the server-assigned entry ID', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    const view = render(<MyProficiencyPanel {...baseProps} onSave={onSave} />);
    await user.type(screen.getByRole('textbox', { name: 'Add a skill or concept' }), 'Basic Python');
    await user.click(screen.getByRole('button', { name: 'Add skill' }));
    const draft = screen.getByRole('group', { name: 'Basic Python' });
    await user.selectOptions(within(draft).getByLabelText('Your comfort with Basic Python'), 'new');
    await user.click(screen.getByRole('button', { name: 'Save proficiency' }));

    view.rerender(
      <MyProficiencyPanel
        {...baseProps}
        entries={[{ id: 'server-entry-1', concept: 'Basic Python', comfort: 'new', note: '', kind: 'manual' }]}
        onSave={onSave}
      />,
    );

    expect(screen.getAllByRole('group', { name: 'Basic Python' })).toHaveLength(1);
    expect(screen.getByLabelText('Your comfort with Basic Python')).toHaveValue('new');
  });

  test('can discard a temporary manual draft without a saved-name collision', async () => {
    const user = userEvent.setup();
    render(<MyProficiencyPanel {...baseProps} />);
    await user.type(screen.getByRole('textbox', { name: 'Add a skill or concept' }), 'Temporary skill');
    await user.click(screen.getByRole('button', { name: 'Add skill' }));
    await user.click(screen.getByRole('button', { name: 'Discard unsaved draft' }));
    expect(screen.queryByRole('group', { name: 'Temporary skill' })).not.toBeInTheDocument();
  });

  test('shows same-field conflicts while preserving local intent and adopting untouched remote fields', async () => {
    const user = userEvent.setup();
    const saved = {
      id: 'manual-basic-python',
      concept: 'Basic Python',
      comfort: 'new' as const,
      note: 'Old note',
      kind: 'manual' as const,
    };
    const view = render(<MyProficiencyPanel {...baseProps} entries={[saved]} />);

    await user.selectOptions(screen.getByLabelText('Your comfort with Basic Python'), 'refresher');
    view.rerender(
      <MyProficiencyPanel {...baseProps} entries={[{ ...saved, comfort: 'comfortable', note: 'Remote note' }]} />,
    );

    expect(screen.getByLabelText('Your comfort with Basic Python')).toHaveValue('refresher');
    expect(screen.getByLabelText('Notes for Basic Python')).toHaveValue('Remote note');
    expect(screen.getByRole('status')).toHaveTextContent('Your edits are kept');
  });

  test('forgets a converged edit before a later reload introduces newer remote values', async () => {
    const user = userEvent.setup();
    const entry = {
      id: 'manual-basic-python',
      concept: 'Basic Python',
      comfort: 'new' as const,
      note: 'Old note',
      kind: 'manual' as const,
    };
    const view = render(<MyProficiencyPanel {...baseProps} entries={[entry]} />);

    const notes = screen.getByRole('textbox', { name: 'Notes for Basic Python' });
    await user.clear(notes);
    await user.type(notes, 'My local note');
    view.rerender(<MyProficiencyPanel {...baseProps} entries={[{ ...entry, note: 'My local note' }]} />);
    expect(screen.getByRole('textbox', { name: 'Notes for Basic Python' })).toHaveValue('My local note');

    view.rerender(
      <MyProficiencyPanel {...baseProps} entries={[{ ...entry, comfort: 'comfortable', note: 'Later remote note' }]} />,
    );
    expect(screen.getByRole('combobox', { name: 'Your comfort with Basic Python' })).toHaveValue('comfortable');
    expect(screen.getByRole('textbox', { name: 'Notes for Basic Python' })).toHaveValue('Later remote note');
  });

  test.each([false, true])(
    'clears converged field intent while another edit is pending (revert=%s)',
    async (revert) => {
      const user = userEvent.setup();
      const entry = {
        id: 'manual-python',
        concept: 'Basic Python',
        comfort: 'new' as const,
        note: 'Old note',
        kind: 'manual' as const,
      };
      const view = render(<MyProficiencyPanel {...baseProps} entries={[entry]} />);
      const notes = screen.getByRole('textbox', { name: 'Notes for Basic Python' });
      const comfort = screen.getByRole('combobox', { name: 'Your comfort with Basic Python' });
      await user.clear(notes);
      await user.type(notes, 'My local note');
      await user.selectOptions(comfort, 'refresher');
      view.rerender(<MyProficiencyPanel {...baseProps} entries={[{ ...entry, note: 'My local note' }]} />);
      if (revert) await user.selectOptions(comfort, 'new');
      view.rerender(<MyProficiencyPanel {...baseProps} entries={[{ ...entry, note: 'Later remote note' }]} />);
      expect(notes).toHaveValue('Later remote note');
      expect(comfort).toHaveValue(revert ? 'new' : 'refresher');
      expect(screen.queryByText(/Some saved fields changed/)).not.toBeInTheDocument();
    },
  );

  test('asks independently about every model requirement and keeps its recommendation distinct from self-report', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    const view = render(
      <MyProficiencyPanel
        {...baseProps}
        requirements={[
          { id: 'python', concept: 'Python', rationale: 'Needed to run the examples.', sourceLabel: 'CV and paper' },
          {
            id: 'statistics',
            concept: 'Statistics',
            rationale: 'Needed to interpret the results.',
            sourceLabel: 'Paper',
          },
        ]}
        onSave={onSave}
      />,
    );

    expect(screen.getAllByText('Model suggestion')).toHaveLength(2);
    expect(screen.getAllByText('User self-report')).toHaveLength(2);
    const python = screen.getByRole('group', { name: 'Python' });
    const statistics = screen.getByRole('group', { name: 'Statistics' });
    expect(within(python).getByText('Are you already comfortable with Python?')).toBeInTheDocument();
    expect(within(statistics).getByText('Are you already comfortable with Statistics?')).toBeInTheDocument();
    expect(within(python).getByLabelText('Your comfort with Python')).toHaveValue('');
    expect(within(statistics).getByLabelText('Your comfort with Statistics')).toHaveValue('');
    await user.selectOptions(within(python).getByLabelText('Your comfort with Python'), 'unsure');
    expect(within(statistics).getByLabelText('Your comfort with Statistics')).toHaveValue('');
    expect(onSave).not.toHaveBeenCalled();

    view.rerender(
      <MyProficiencyPanel
        {...baseProps}
        requirements={[
          { id: 'python', concept: 'Python', rationale: 'Updated evidence.', sourceLabel: 'Paper' },
          {
            id: 'statistics',
            concept: 'Statistics',
            rationale: 'Needed to interpret the results.',
            sourceLabel: 'Paper',
          },
          { id: 'algebra', concept: 'Algebra', rationale: 'Needed for the notation.', sourceLabel: 'Paper' },
        ]}
      />,
    );
    expect(screen.getByLabelText('Your comfort with Python')).toHaveValue('unsure');
    expect(screen.getByLabelText('Your comfort with Algebra')).toHaveValue('');
  });

  test('adapts saved model requirements into requirement drafts instead of manual cards', () => {
    const entries = adaptProficiencyEntries([
      {
        id: 'manual-python',
        concept: 'Python',
        comfort: 'new',
        notes: 'Self-reported.',
        source_kind: 'user_manual',
      },
      {
        id: 'requirement-python',
        concept: 'Python',
        comfort: 'refresher',
        notes: 'Saved answer.',
        source_kind: 'model_requirement',
        topic_id: 'topic-1',
        assessment_id: 'assessment-1',
        requirement_id: 'python',
      },
    ]);

    expect(entries).toEqual([
      expect.objectContaining({ id: 'manual-python', concept: 'Python', kind: 'manual', comfort: 'new' }),
      expect.objectContaining({
        id: 'requirement-python',
        concept: 'Python',
        kind: 'requirement',
        requirementId: 'python',
        comfort: 'refresher',
      }),
    ]);
    expect(entries.filter((entry) => entry.kind === 'manual')).toHaveLength(1);
    expect(hasDuplicateConcept('Python', entries)).toBe(true);
    render(
      <MyProficiencyPanel
        {...baseProps}
        requirements={[{ id: 'python', concept: 'Python', rationale: 'Runs examples.', sourceLabel: 'Assessment' }]}
        entries={entries}
      />,
    );
    expect(screen.getAllByRole('group', { name: 'Python' })).toHaveLength(2);
    expect(
      within(screen.getByRole('region', { name: 'Suggested requirements' })).getByLabelText('Your comfort with Python'),
    ).toHaveValue('refresher');
    expect(
      within(screen.getByRole('region', { name: 'Your skills and concepts' })).getByLabelText(
        'Your comfort with Python',
      ),
    ).toHaveValue('new');
  });

  test('binds a saved answer by topic, assessment, and requirement identity rather than concept or requirement alone', () => {
    const entries = adaptProficiencyEntries([
      {
        id: 'req-row-old',
        concept: 'Python',
        comfort: 'new',
        notes: 'Old assessment answer.',
        source_kind: 'model_requirement',
        topic_id: 'topic-a',
        assessment_id: 'assessment-old',
        requirement_id: 'req-python',
      },
      {
        id: 'req-row-current',
        concept: 'Python',
        comfort: null,
        notes: null,
        source_kind: 'model_requirement',
        topic_id: 'topic-a',
        assessment_id: 'assessment-current',
        requirement_id: 'req-python',
      },
      {
        id: 'manual-python',
        concept: 'Python',
        comfort: 'refresher',
        notes: 'Manual self-report.',
        source_kind: 'user_manual',
      },
    ]);

    expect(
      createRequirementDraft(
        {
          id: 'req-python',
          concept: 'Python',
          rationale: 'Runs examples.',
          sourceLabel: 'S1',
          topicId: 'topic-a',
          assessmentId: 'assessment-current',
        },
        entries,
      ),
    ).toEqual({
      id: 'req-row-current',
      concept: 'Python',
      comfort: '',
      note: '',
      kind: 'requirement',
      requirementId: 'req-python',
      topicId: 'topic-a',
      assessmentId: 'assessment-current',
    });
  });

  test('model requirement names do not count as duplicate manual skills', async () => {
    const requirements = adaptProficiencyEntries([
      {
        id: 'requirement-python',
        concept: 'Python',
        comfort: null,
        notes: '',
        source_kind: 'model_requirement',
        topic_id: 'topic-1',
        assessment_id: 'assessment-1',
        requirement_id: 'python',
      },
    ]);

    expect(hasDuplicateConcept('Python', requirements)).toBe(false);
    const user = userEvent.setup();
    render(
      <MyProficiencyPanel
        {...baseProps}
        requirements={[{ id: 'python', concept: 'Python', rationale: 'Runs examples.', sourceLabel: 'Assessment' }]}
      />,
    );
    await user.type(screen.getByRole('textbox', { name: 'Add a skill or concept' }), 'Python');
    await user.click(screen.getByRole('button', { name: 'Add skill' }));
    expect(screen.getAllByRole('group', { name: 'Python' })).toHaveLength(2);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('uses the exact edited CV filename and waits for explicit upload submission', async () => {
    const user = userEvent.setup();
    const onUploadCv = vi.fn(async () => undefined);
    render(<MyProficiencyPanel {...baseProps} onUploadCv={onUploadCv} />);
    const file = new File(['Synthetic CV'], 'resume.pdf', { type: 'application/pdf' });
    fireEvent.change(uploadInput(), { target: { files: [file] } });
    const filename = screen.getByRole('textbox', { name: 'CV filename' });
    await user.clear(filename);
    await user.type(filename, 'Research CV.pdf');

    expect(onUploadCv).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Upload CV' }));
    await waitFor(() => expect(onUploadCv).toHaveBeenCalledWith(file, 'Research CV.pdf'));
  });

  test('keeps manual answers visible and reports a proficiency save failure', async () => {
    const user = userEvent.setup();
    const onSave = vi.fn(async () => {
      throw new Error('Could not save proficiency.');
    });
    render(<MyProficiencyPanel {...baseProps} onSave={onSave} />);
    await user.type(screen.getByRole('textbox', { name: 'Add a skill or concept' }), 'Linear algebra');
    await user.click(screen.getByRole('button', { name: 'Add skill' }));
    const skill = screen.getByRole('group', { name: 'Linear algebra' });
    await user.selectOptions(within(skill).getByLabelText('Your comfort with Linear algebra'), 'refresher');
    await user.click(screen.getByRole('button', { name: 'Save proficiency' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not save proficiency.');
    expect(within(skill).getByLabelText('Your comfort with Linear algebra')).toHaveValue('refresher');
  });

  test('prevents a second proficiency save while the first save is pending', async () => {
    let finishSave: (() => void) | undefined;
    const onSave = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          finishSave = resolve;
        }),
    );
    render(<MyProficiencyPanel {...baseProps} onSave={onSave} />);
    const saveButton = screen.getByRole('button', { name: 'Save proficiency' });

    fireEvent.click(saveButton);
    fireEvent.click(saveButton);

    expect(onSave).toHaveBeenCalledTimes(1);
    await act(async () => finishSave?.());
  });

  test('keeps the selected file and editable name visible when duplicate-name upload fails', async () => {
    const user = userEvent.setup();
    const onUploadCv = vi.fn(async () => {
      throw new Error('A CV with this filename already exists. Rename it and try again.');
    });
    render(<MyProficiencyPanel {...baseProps} onUploadCv={onUploadCv} />);
    const file = new File(['Synthetic CV'], 'resume.pdf', { type: 'application/pdf' });
    fireEvent.change(uploadInput(), { target: { files: [file] } });
    await user.click(screen.getByRole('button', { name: 'Upload CV' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/already exists.*Rename it/i);
    expect(screen.getByRole('textbox', { name: 'CV filename' })).toHaveValue('resume.pdf');
    expect(uploadInput().files?.[0]).toBe(file);
  });

  test('shows a text-only extraction preview and scopes full-CV inclusion to the active conversation', async () => {
    const user = userEvent.setup();
    const onIncludeCvChange = vi.fn();
    render(
      <MyProficiencyPanel
        {...baseProps}
        cvs={[
          {
            id: 'cv-1',
            originalName: 'Research CV.pdf',
            originalUrl: '/api/profile/cvs/cv-1/original',
            status: 'ready',
            extractedText: 'Synthetic extracted CV text.',
            extractionDiagnostics: [],
          },
        ]}
        selectedCvId="cv-1"
        activeConversationId="conversation-1"
        onIncludeCvChange={onIncludeCvChange}
      />,
    );

    expect(screen.getByText('Synthetic extracted CV text.')).toBeInTheDocument();
    expect(
      screen.getByText(/Turn this on to add the complete extracted CV text to each message in this conversation/),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('checkbox', { name: 'Always include CV in Default' }));
    expect(onIncludeCvChange).toHaveBeenCalledWith(true);
  });

  test('describes full CV inclusion as active only when the preference is enabled', () => {
    render(
      <MyProficiencyPanel
        {...baseProps}
        cvs={[
          {
            id: 'cv-1',
            originalName: 'Research CV.pdf',
            originalUrl: '/api/profile/cvs/cv-1/original',
            status: 'ready',
            extractedText: 'Synthetic extracted CV text.',
            extractionDiagnostics: [],
          },
        ]}
        selectedCvId="cv-1"
        activeConversationId="conversation-1"
        includeCv
      />,
    );

    expect(
      screen.getByText(/The complete extracted CV text is added to each message in this conversation/),
    ).toBeInTheDocument();
  });

  test('allows disabling always-include after the selected CV becomes unavailable', async () => {
    const user = userEvent.setup();
    const onIncludeCvChange = vi.fn();
    render(
      <MyProficiencyPanel
        {...baseProps}
        cvs={[
          {
            id: 'cv-1',
            originalName: 'Revoked CV.pdf',
            originalUrl: '/api/profile/cvs/cv-1/original',
            status: 'revoked',
            extractedText: '',
            extractionDiagnostics: [],
          },
        ]}
        selectedCvId="cv-1"
        activeConversationId="conversation-1"
        includeCv
        onIncludeCvChange={onIncludeCvChange}
      />,
    );

    const toggle = screen.getByRole('checkbox', { name: 'Always include CV in Default' });
    expect(toggle).toBeChecked();
    expect(toggle).toBeEnabled();
    await user.click(toggle);
    expect(onIncludeCvChange).toHaveBeenCalledWith(false);
  });

  test('failed CVs show extraction diagnostics and original download but cannot be selected', () => {
    const onSelectCv = vi.fn();
    render(
      <MyProficiencyPanel
        {...baseProps}
        cvs={[
          {
            id: 'cv-failed',
            originalName: 'Failed CV.pdf',
            originalUrl: '/api/profile/cvs/cv-failed/original',
            status: 'error',
            extractedText: '',
            extractionDiagnostics: ['No text was extracted.', 'The file appears to be image-only.'],
          },
        ]}
        onSelectCv={onSelectCv}
      />,
    );

    expect(screen.getByRole('button', { name: 'Failed CV.pdf' })).toBeDisabled();
    expect(screen.getByText(/No text was extracted/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Download original CV' })).toHaveAttribute(
      'href',
      '/api/profile/cvs/cv-failed/original',
    );
    expect(onSelectCv).not.toHaveBeenCalled();
  });
});
