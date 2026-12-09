import assert from 'node:assert/strict';
import {test} from 'node:test';
import {dayRequestUsage} from '../src/app/day-request-quota.ts';
import {normalizePersonName} from '../src/app/person-name.ts';

const date = {year:1405,month:7,day:16};
const note = (changes={}) => ({team_id:'monitoring',member_name:'علی رضایی',kind:'unavailable',...date,...changes});

test('both shift requests on one date consume one day; deleted, other-person/team/type notes do not consume it',()=>{
 const notes=[note({shift:'morning'}),note({shift:'night'}),note({day:17,deleted_at:'deleted'}),note({day:18,kind:'preferred'}),note({day:19,team_id:'db'}),note({day:20,member_name:'Someone else'}),note({day:21,is_expired:true})];
 assert.deepEqual(dayRequestUsage(notes,'monitoring','علی رضایی','unavailable',date),{used:2,includesDate:true});
 assert.deepEqual(dayRequestUsage(notes,'monitoring','علی رضایی','preferred',date),{used:1,includesDate:false});
});

test('planning-period boundaries include next month through the 15th and handle year rollover',()=>{
 const notes=[note({month:12,day:15}),note({month:12,day:16}),note({year:1406,month:1,day:15}),note({year:1406,month:1,day:16})];
 assert.deepEqual(dayRequestUsage(notes,'monitoring','علی رضایی','unavailable',{year:1406,month:1,day:14}),{used:2,includesDate:false});
 assert.deepEqual(dayRequestUsage(notes,'monitoring','علی رضایی','unavailable',{year:1406,month:1,day:16}),{used:1,includesDate:true});
});

test('legacy request kinds and normalized names still consume the same allowance',()=>{
 const notes=[note({member_name:'علي رضايي',kind:undefined})];
 assert.deepEqual(dayRequestUsage(notes,'monitoring','علی رضایی','unavailable',date,normalizePersonName),{used:1,includesDate:true});
});
