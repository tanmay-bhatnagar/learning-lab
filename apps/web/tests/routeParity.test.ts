import { describe, expect, test, vi } from 'vitest';
import { stream } from '../src/api/client';
import { streamDocumentSummary } from '../src/api/documentMap';
import { getLearnerContext } from '../src/api/learnerContext';
import { readPrerequisites, readSavedPrerequisites } from '../src/api/prerequisites';
import {
  createProficiencyEntry,
  cvOriginalUrl,
  getCvText,
  getProficiency,
  getProfile,
  revokeCv,
  saveProficiencyBatch,
  selectCv,
  updateProficiencyEntry,
  uploadCv,
} from '../src/api/profile';
import { getTopicProgress, saveTopicProgress } from '../src/api/topicProgress';
import {
  assetApiUrl,
  conversationChatPath,
  conversationLearnerContextPath,
  conversationMessagesPath,
  conversationPath,
  conversationPathSelectionPath,
  conversationPrerequisiteImportsPath,
  conversationReprocessPath,
  conversationsPath,
  conversationSummaryImportsPath,
  fileChunksPath,
  fileMapPath,
  fileMarkdownPath,
  fileOriginalPath,
  fileSectionSummaryPath,
  learningGoalPath,
  originalPdfUrl,
  retrievalTracePath,
  sectionPrerequisitesPath,
  topicFilesPath,
  topicPath,
  topicProgressDraftPath,
} from '../src/api/urls';
import backendRoutes from './fixtures/backendRoutes.json';

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
type Request = [Method, string];

const routes = Object.entries(backendRoutes as Record<string, string[]>).map(([template, methods]) => ({
  template,
  methods,
  pattern: new RegExp(`^${template.replace(/\{[^}]+\}/g, '[^/]+')}$`),
}));

const topic = 'topic a/1';
const file = 'file#1';
const section = 'section?1';
const conversation = 'conv%1';

function routeFor([method, url]: Request) {
  const path = url.replace(/[?#].*$/, '');
  const matches = routes.filter((route) => route.pattern.test(path));
  expect(
    matches.map((route) => route.template),
    `${method} ${url} matches one backend route`,
  ).toHaveLength(1);
  expect(matches[0].methods, `${method} ${url}`).toContain(method);
  return `${method} ${matches[0].template}`;
}

const api = (path: string) => `/api${path}`;

const hookRequests: Request[] = [
  ['GET', '/api/models'],
  ['GET', '/api/topics'],
  ['POST', '/api/topics'],
  ['GET', '/api/settings'],
  ['PUT', '/api/settings'],
  ['GET', api(topicPath(topic))],
  ['GET', api(topicFilesPath(topic))],
  ['POST', api(topicFilesPath(topic))],
  ['PUT', api(learningGoalPath(topic))],
  ['GET', api(conversationsPath(topic))],
  ['POST', api(conversationsPath(topic))],
  ['PATCH', api(conversationPath(topic, conversation))],
  ['GET', api(`${conversationMessagesPath(topic, conversation)}?include_versions=true`)],
  ['PUT', api(conversationPathSelectionPath(topic, conversation))],
  ['POST', api(conversationChatPath(topic, conversation))],
  ['POST', api(conversationReprocessPath(topic, conversation))],
  ['POST', api(conversationSummaryImportsPath(topic, conversation))],
  ['POST', api(conversationPrerequisiteImportsPath(topic, conversation))],
  ['PATCH', api(conversationLearnerContextPath(topic, conversation))],
  ['GET', api(fileMarkdownPath(topic, file))],
  ['GET', api(fileOriginalPath(topic, file))],
  ['GET', originalPdfUrl(topic, file, 3)],
  ['GET', api(fileChunksPath(topic, file))],
  ['GET', api(fileMapPath(topic, file))],
  ['POST', api(fileMapPath(topic, file))],
  ['POST', api(sectionPrerequisitesPath(topic, file, section))],
  ['GET', assetApiUrl(topic, file, 'figure 1')],
  ['POST', api(retrievalTracePath(topic))],
  ['POST', api(topicProgressDraftPath(topic))],
];

async function recordClientRequests(): Promise<Request[]> {
  const recorded: Request[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      recorded.push([(init?.method ?? 'GET') as Method, url]);
      return Response.json({ detail: 'recorded' }, { status: 503 });
    }),
  );
  const signal = new AbortController().signal;
  const calls: Promise<unknown>[] = [
    getProfile(),
    getProficiency(),
    saveProficiencyBatch({ expected_revision: 0, additions: [], updates: [] }),
    uploadCv(new File(['%PDF'], 'cv.pdf'), 'cv.pdf'),
    getCvText('cv/1'),
    selectCv('cv/1', 0),
    revokeCv('cv/1', 0),
    createProficiencyEntry({ concept: 'Algebra', comfort: 'new', notes: '', expected_revision: 0 }),
    updateProficiencyEntry('entry 1', { expected_revision: 0 } as Parameters<typeof updateProficiencyEntry>[1]),
    getTopicProgress(topic),
    saveTopicProgress(topic, { expected_revision: 0, progress: 'Covered eigenvalues.' }),
    getLearnerContext(topic, conversation),
    readPrerequisites(topic, file),
    readPrerequisites(topic, file, section),
    readSavedPrerequisites(topic, file, 'assessment 1'),
    stream(conversationChatPath(topic, conversation), {}, signal, () => {}),
    streamDocumentSummary(fileSectionSummaryPath(topic, file, section), {}, signal, () => {}),
  ];
  const outcomes = await Promise.allSettled(calls);
  expect(outcomes.every((outcome) => outcome.status === 'rejected')).toBe(true);
  recorded.push(['GET', cvOriginalUrl('cv/1')]);
  return recorded;
}

describe('browser requests and backend routes', () => {
  test('every request issued by the API client modules targets a backend route with that method', async () => {
    const recorded = await recordClientRequests();
    expect(recorded).toHaveLength(18);
    recorded.forEach(routeFor);
  });

  test('every hook-level request path built from the URL helpers targets a backend route with that method', () => {
    hookRequests.forEach(routeFor);
  });

  test('ids are encoded into a single path segment', () => {
    expect(topicPath(topic)).toBe('/topics/topic%20a%2F1');
    expect(fileSectionSummaryPath(topic, file, section)).toBe(
      '/topics/topic%20a%2F1/files/file%231/map/sections/section%3F1/summary',
    );
    expect(conversationPath(topic, conversation)).toBe('/topics/topic%20a%2F1/conversations/conv%251');
    expect(cvOriginalUrl('cv/1')).toBe('/api/profile/cvs/cv%2F1/original');
  });

  test('backend routes the browser does not call are an explicit, reviewed list', async () => {
    const used = new Set([...(await recordClientRequests()), ...hookRequests].map(routeFor));
    const unused = routes
      .flatMap((route) => route.methods.map((method) => `${method} ${route.template}`))
      .filter((route) => !used.has(route))
      .sort();
    expect(unused).toEqual([
      'DELETE /api/topics/{topic}',
      'GET /api/health',
      'GET /api/topics/{topic}/files/{file_id}/map/sections/{section_id}',
      'GET /api/topics/{topic}/files/{file_id}/parsed',
      'GET /api/topics/{topic}/messages',
      'GET /api/topics/{topic}/query-traces',
      'PATCH /api/topics/{topic}',
      'POST /api/topics/{topic}/chat',
      'POST /api/topics/{topic}/reprocess',
      'PUT /api/topics/{topic}',
      'PUT /api/topics/{topic}/path',
    ]);
  });
});
