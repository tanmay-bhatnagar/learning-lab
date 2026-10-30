export type Activity =
  | 'idle'
  | 'sending'
  | 'selectingPath'
  | 'uploading'
  | 'savingSettings'
  | 'savingGoal'
  | 'savingProficiency'
  | 'managingCv'
  | 'refreshingProficiency'
  | 'savingLearnerContext'
  | 'refreshingProgress'
  | 'savingProgress'
  | 'generatingProgress'
  | 'generatingPrerequisites'
  | 'importingPrerequisites'
  | 'buildingMap'
  | 'generatingSummary'
  | 'importingSummary';

export type ActivityOp =
  | 'send'
  | 'selectPath'
  | 'upload'
  | 'saveSettings'
  | 'saveGoal'
  | 'saveProficiency'
  | 'manageCv'
  | 'refreshProficiency'
  | 'saveLearnerContext'
  | 'refreshProgress'
  | 'saveProgress'
  | 'generateProgress'
  | 'generatePrerequisites'
  | 'importPrerequisites'
  | 'selectModel'
  | 'buildMap'
  | 'generateSummary'
  | 'importSummary';

export function activityForOp(op: ActivityOp): Activity {
  switch (op) {
    case 'send':
      return 'sending';
    case 'selectPath':
      return 'selectingPath';
    case 'upload':
      return 'uploading';
    case 'saveSettings':
    case 'selectModel':
      return 'savingSettings';
    case 'saveGoal':
      return 'savingGoal';
    case 'saveProficiency':
      return 'savingProficiency';
    case 'manageCv':
      return 'managingCv';
    case 'refreshProficiency':
      return 'refreshingProficiency';
    case 'saveLearnerContext':
      return 'savingLearnerContext';
    case 'refreshProgress':
      return 'refreshingProgress';
    case 'saveProgress':
      return 'savingProgress';
    case 'generateProgress':
      return 'generatingProgress';
    case 'generatePrerequisites':
      return 'generatingPrerequisites';
    case 'importPrerequisites':
      return 'importingPrerequisites';
    case 'buildMap':
      return 'buildingMap';
    case 'generateSummary':
      return 'generatingSummary';
    case 'importSummary':
      return 'importingSummary';
  }
}

export function isBusy(activity: Activity): boolean {
  return activity !== 'idle';
}

export function uploadBlockedReason(
  activity: Activity,
  options: { topicReady: boolean; hasTopic: boolean },
): string | null {
  if (!options.hasTopic) return 'Choose a topic before adding PDFs.';
  if (!options.topicReady) return 'Wait for this topic to finish loading before adding files.';
  if (isBusy(activity)) return 'Finish the current action before adding files.';
  return null;
}
