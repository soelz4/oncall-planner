import assert from 'node:assert/strict';
import { test } from 'node:test';
import { deliveryBatch, browserPreferenceKey } from '../src/app/browser-notifications.ts';
import { readLinkedSelection } from '../src/app/planner-draft.ts';

const event = (id, extra = {}) => ({id:`event:${id}`, event_id:id, reminder_day:'', unread:true, notify:true, ...extra});
const reminder = day => ({id:`reminder:${day}`, event_id:null, reminder_day:day, unread:true, notify:true});
const inbox = (items, latest = 20, day = '') => ({items, latest_event_id:latest, reminder_day:day, unread_count:items.length});

test('enabling notifications does not replay historical events, but shows the daily reminder', () => {
  const batch = deliveryBatch(inbox([event(20), reminder('1405-08-10')], 20, '1405-08-10'), null);
  assert.deepEqual(batch.items.map(i => i.id), ['reminder:1405-08-10']);
  assert.deepEqual(batch.next, {event:20, reminder:'1405-08-10'});
});
test('only new, unread actions by other people generate browser alerts', () => {
  const batch = deliveryBatch(inbox([event(20), event(19, {notify:false}), event(18, {unread:false}), event(10)]), {event:10,reminder:''});
  assert.deepEqual(batch.items.map(i => i.event_id), [20]);
  assert.equal(batch.next.event, 20);
});
test('repeat polls, other tabs and older responses do not repeat events or reminders', () => {
  const previous = {event:20,reminder:'1405-08-10'};
  const batch = deliveryBatch(inbox([event(20), reminder('1405-08-10')], 20, '1405-08-10'), previous);
  assert.deepEqual(batch.items, []);
  assert.deepEqual(deliveryBatch(inbox([event(10)],10),previous).next, previous);
  assert.equal(deliveryBatch(inbox([reminder('1405-08-11')],20,'1405-08-11'),previous).items.length,1);
  assert.notEqual(browserPreferenceKey('user-a'),browserPreferenceKey('user-b'));
});
test('notification links select the authorized team and exact period; malformed links are ignored', () => {
  assert.deepEqual(readLinkedSelection('?team=cbs&year=1405&month=7&day=16&count=30',['cbs']), {team:'cbs',period:{year:1405,month:7,day:16,count:30}});
  for (const search of ['?team=db&year=1405&month=7&day=16&count=30','?team=cbs&year=1405&month=13&day=16&count=30','?team=cbs','?team=cbs&year=1405&month=7&day=16&count=999']) assert.equal(readLinkedSelection(search,['cbs']),null);
});
