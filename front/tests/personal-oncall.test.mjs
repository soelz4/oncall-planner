import assert from 'node:assert/strict';
import {test} from 'node:test';
import {ownMemberNames, ownOncallDays} from '../src/app/personal-oncall.ts';
import {normalizePersonName} from '../src/app/person-name.ts';

test('roster email identifies the signed-in person across groups and canonical name variants',()=>{
 const aliases={'کاربرآزمایشی':'کاربر آزمایشی'};
 const normalize=name=>normalizePersonName(name,aliases);
 const members={l1:[{firstName:'كاربرآزمايشي',lastName:'',email:'USER@example.test'}],l2:[{firstName:'کاربر',lastName:'آزمایشی',email:'user@example.test'}],planners:[{firstName:'Someone',lastName:'Else',email:'other@example.test'}]};
 const names=ownMemberNames(members,' user@EXAMPLE.test ',normalize);
 assert.deepEqual([...names],['کاربر آزمایشی']);
 assert.deepEqual([...ownOncallDays({l1:['كاربر آزمايشي','','Someone Else'],l2:['','کاربرآزمایشی','']},names,normalize)],[0,1]);
});

test('missing or unrelated email never highlights another member',()=>{
 const members={l1:[{firstName:'Same',lastName:'Name',email:'someone@example.test'},{firstName:'Blank',lastName:'Email',email:''}]};
 for(const email of ['', '  ', 'other@example.test']) {
  const names=ownMemberNames(members,email);
  assert.equal(names.size,0);
  assert.equal(ownOncallDays({l1:['Same Name','Blank Email']},names).size,0);
 }
});

test('all layers and Monitoring shifts contribute one highlight per date, with no fixed month range',()=>{
 const names=new Set(['Me']);
 assert.deepEqual([...ownOncallDays({l1:['Other','Me'],l2:['Me','Me']},names)].sort(),[0,1]);
 const shifts={cm_m1:Array(31).fill('Other'),internal_n:Array(31).fill('Other')};
 shifts.cm_m1[0]='Me';shifts.internal_n[30]='Me';
 assert.deepEqual([...ownOncallDays(shifts,names)],[0,30]);
 shifts.cm_m1[0]='Other';
 assert.deepEqual([...ownOncallDays(shifts,names)],[30]);
 assert.equal(ownOncallDays({l1:[]},names).size,0);
});
