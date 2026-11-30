import { describe, expect, test } from 'vitest';
import { activityForOp, isBusy, uploadBlockedReason } from '../src/state/activity';

describe('activity', () => {
  test('activityForOp maps operations to activity labels', () => {
    expect(activityForOp('send')).toBe('sending');
    expect(activityForOp('selectModel')).toBe('savingSettings');
    expect(activityForOp('saveGoal')).toBe('savingGoal');
    expect(activityForOp('saveProficiency')).toBe('savingProficiency');
    expect(activityForOp('manageCv')).toBe('managingCv');
    expect(activityForOp('refreshProficiency')).toBe('refreshingProficiency');
    expect(activityForOp('saveLearnerContext')).toBe('savingLearnerContext');
  });

  test('isBusy matches original busy flag semantics (excludes topic creation)', () => {
    expect(isBusy('idle')).toBe(false);
    expect(isBusy('sending')).toBe(true);
    expect(isBusy('uploading')).toBe(true);
    expect(isBusy('savingSettings')).toBe(true);
    expect(isBusy('savingGoal')).toBe(true);
    expect(isBusy('savingProficiency')).toBe(true);
    expect(isBusy('managingCv')).toBe(true);
    expect(isBusy('refreshingProficiency')).toBe(true);
    expect(isBusy('savingLearnerContext')).toBe(true);
  });

  test('uploadBlockedReason mirrors upload guard messages', () => {
    expect(uploadBlockedReason('idle', { hasTopic: false, topicReady: true })).toMatch(/Choose a topic/i);
    expect(uploadBlockedReason('sending', { hasTopic: false, topicReady: false })).toMatch(/Choose a topic/i);
    expect(uploadBlockedReason('idle', { hasTopic: true, topicReady: false })).toMatch(/finish loading/i);
    expect(uploadBlockedReason('sending', { hasTopic: true, topicReady: false })).toMatch(/finish loading/i);
    expect(uploadBlockedReason('sending', { hasTopic: true, topicReady: true })).toMatch(/Finish the current action/i);
    expect(uploadBlockedReason('idle', { hasTopic: true, topicReady: true })).toBeNull();
  });
});
