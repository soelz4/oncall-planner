import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { acknowledgeWorkingPlan, completePlan, plannerKey, readPlannerSelection, readWorkingPlan, removeWorkingPlan, writePlannerSelection, writeWorkingPlan } from '../src/app/planner-draft.ts';

class Storage {
  values = new Map();
  getItem(key) { return this.values.get(key) ?? null; }
  setItem(key, value) { this.values.set(key, String(value)); }
  removeItem(key) { this.values.delete(key); }
}
beforeEach(() => { globalThis.localStorage = new Storage(); globalThis.sessionStorage = new Storage(); });
const period = {year:1405, month:7, day:16, count:2};
const key = plannerKey('person', 'db', period);
const plan = {assignments:{l1:['A','B']}, notes:['Original notes'], holidays:['1405/07/17'], baseSavedAt:null};

test('unsaved auto-filled plan and exact notes survive navigation/reload', () => {
  writeWorkingPlan(key, plan);
  assert.deepEqual(readWorkingPlan(key, null, ['l1'], 2, plan.holidays), plan);
  removeWorkingPlan(key);
  assert.equal(readWorkingPlan(key, null, ['l1'], 2, plan.holidays), null);
});
test('manual and incomplete plans retain work but never show stale auto-fill notes', () => {
  writeWorkingPlan(key, {...plan, notes:[]});
  assert.deepEqual(readWorkingPlan(key,null,['l1'],2,plan.holidays).notes, []);
  writeWorkingPlan(key, {...plan, assignments:{l1:['A','']}});
  const restored = readWorkingPlan(key,null,['l1'],2,plan.holidays);
  assert.deepEqual(restored.assignments, {l1:['A','']});
  assert.deepEqual(restored.notes, []);
  assert.equal(completePlan(restored.assignments,['l1'],2), false);
});
test('changed holiday context hides notes, but keeps unsaved assignments', () => {
  writeWorkingPlan(key, plan);
  assert.deepEqual(readWorkingPlan(key,null,['l1'],2,[]).notes, []);
  assert.deepEqual(readWorkingPlan(key,null,['l1'],2,[]).assignments, plan.assignments);
});
test('changed day requests hide explanations while preserving unsaved work',()=>{
 writeWorkingPlan(key,{...plan,availabilityVersion:2});
 assert.deepEqual(readWorkingPlan(key,null,['l1'],2,plan.holidays,2).notes,plan.notes);
 const restored=readWorkingPlan(key,null,['l1'],2,plan.holidays,3);
 assert.deepEqual(restored.assignments,plan.assignments);
 assert.deepEqual(restored.notes,[]);
});
test('a newer shared server version wins over an older browser draft', () => {
  writeWorkingPlan(key, plan);
  assert.equal(readWorkingPlan(key,'new-version',['l1'],2,plan.holidays), null);
  assert.equal(localStorage.getItem(key), null);
});

test('submission clears only the submitted browser snapshot', () => {
  const submitted={assignments:plan.assignments,notes:plan.notes,monitoring_options:{},availability_version:0};
  writeWorkingPlan(key,plan);
  acknowledgeWorkingPlan(key,'saved',submitted);
  assert.equal(localStorage.getItem(key),null);
});
test('edits made while submitting survive reload against the newly saved server version', () => {
  const submitted={assignments:plan.assignments,notes:plan.notes,monitoring_options:{},availability_version:0};
  const edited={...plan,assignments:{l1:['B','A']},notes:[]};
  writeWorkingPlan(key,edited);
  acknowledgeWorkingPlan(key,'saved',submitted);
  const restored=readWorkingPlan(key,'saved',['l1'],2,plan.holidays);
  assert.deepEqual(restored.assignments,edited.assignments);
  assert.equal(restored.baseSavedAt,'saved');
});
test('cache is isolated by authenticated user, team, and exact period', () => {
  writeWorkingPlan(key, plan);
  for (const other of [plannerKey('other','db',period),plannerKey('person','infra',period),plannerKey('person','db',{...period,month:8}),plannerKey('person','db',{...period,count:3})]) {
    assert.equal(readWorkingPlan(other,null,['l1'],2,plan.holidays), null);
  }
});
test('malformed cache and schema changes are ignored safely', () => {
  localStorage.setItem(key, '{broken');
  assert.equal(readWorkingPlan(key,null,['l1'],2,[]), null);
  writeWorkingPlan(key, plan);
  assert.equal(readWorkingPlan(key,null,['l1','l2'],2,[]), null);
});
test('fresh visits open today; same tab remembers navigation only within the current reporting period', () => {
  assert.equal(readPlannerSelection('person',period,['db']), null);
  writePlannerSelection('person','db',{...period,month:6},period);
  assert.deepEqual(readPlannerSelection('person',period,['db']), {team:'db',period:{...period,month:6}});
  assert.equal(readPlannerSelection('person',{...period,month:8},['db']), null);
  assert.equal(readPlannerSelection('person',period,['infra']), null);
  assert.equal(readPlannerSelection('other',period,['db']), null);
});
test('blocked browser storage never prevents normal planner use', () => {
  globalThis.localStorage = {getItem(){throw Error('blocked')},setItem(){throw Error('quota')},removeItem(){throw Error('blocked')}};
  assert.equal(readWorkingPlan(key,null,['l1'],2,[]),null);
  assert.doesNotThrow(() => writeWorkingPlan(key,plan));
  assert.doesNotThrow(() => removeWorkingPlan(key));
});
