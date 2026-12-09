import assert from 'node:assert/strict';
import test from 'node:test';
import { changedTopics, mutationTopics } from '../src/app/data-updates.ts';

test('all persisted UI mutations refresh only dependent data', () => {
  const cases = [
    ['POST', '/api/requests', ['requests', 'draft']], ['POST', '/api/requests/upload', ['requests', 'draft']],
    ['POST', '/api/requests/42/review', ['requests']], ['DELETE', '/api/requests/42', ['requests']],
    ['POST', '/api/requests/finalize', ['requests', 'history']], ['DELETE', '/api/final-exports/42?team_id=cbs', ['requests', 'history']],
    ['POST', '/api/mattermost/send', ['requests']], ['POST', '/api/schedules', ['history']],
    ['POST', '/api/availability-notes', ['availability']], ['DELETE', '/api/availability-notes/42', ['availability']],
    ['PUT', '/api/teams/cbs/members', ['members']], ['PUT', '/api/teams/cbs/draft', ['draft']], ['PUT', '/api/calendar', ['calendar']],
  ];
  for (const [method, path, expected] of cases) assert.deepEqual(mutationTopics(path, method), expected, path);
});

test('reads, exports, auto-fill and notification acknowledgments never invalidate data', () => {
  for (const path of ['/api/requests/export', '/api/export', '/api/schedules/suggest', '/api/schedules/insights', '/api/notifications']) {
    assert.deepEqual(mutationTopics(path, 'POST'), [], path);
  }
  assert.deepEqual(mutationTopics('/api/requests', 'GET'), []);
  assert.deepEqual(mutationTopics('/api/teams/cbs/members', 'GET'), []);
});

test('unchanged heartbeats are quiet; first snapshot and each changed scope refresh correctly', () => {
  const first = { requests: 'requests:cbs=1', history: '', clock: '1405/8/15' };
  assert.deepEqual(changedTopics(null, first), ['requests', 'history', 'clock']);
  assert.deepEqual(changedTopics(first, { ...first }), []);
  assert.deepEqual(changedTopics(first, { ...first, requests: 'requests:cbs=2' }), ['requests']);
  assert.deepEqual(changedTopics(first, { ...first, clock: '1405/8/16' }), ['clock']);
  assert.deepEqual(changedTopics(first, { requests: '' }), ['requests']);
});
