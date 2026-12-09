import assert from 'node:assert/strict';
import {test} from 'node:test';
import {monitoringChoiceError,monitoringPairsForDate,pairShiftLabel,readMonitoringOptions} from '../src/app/monitoring-plan.ts';
const roles=[{id:'cm_m1',shift:'morning'},{id:'cm_n1',shift:'night'}],days=[{jalali:'1405/07/16'},{jalali:'1405/07/17'},{jalali:'1405/07/18'}];
test('Monitoring manual edits enforce next-day rest in both directions and allow two days later',()=>{
 const current={cm_m1:['','',''],cm_n1:['A','','']};
 assert.match(monitoringChoiceError(current,roles,days,[],'cm_m1',1,'A'),/استراحت/);
 assert.match(monitoringChoiceError(current,roles,days,[],'cm_n1',1,'A'),/استراحت/);
 assert.equal(monitoringChoiceError(current,roles,days,[],'cm_m1',2,'A'),'');
 assert.match(monitoringChoiceError({cm_m1:['','A',''],cm_n1:['','','']},roles,days,[],'cm_n1',0,'A'),/استراحت/);
 assert.equal(monitoringChoiceError(current,roles,days,[],'cm_n1',0,''),'');
});
test('shift-specific unavailability blocks only the selected shift; defaults and malformed cached rules are safe',()=>{
 const current={cm_m1:['','',''],cm_n1:['','','']},notes=[{member_name:'A',date:days[0].jalali,shift:'morning',deleted_at:null}];
 assert.match(monitoringChoiceError(current,roles,days,notes,'cm_m1',0,'A'),/عدم آنکالی/);
 assert.equal(monitoringChoiceError(current,roles,days,notes,'cm_n1',0,'A'),'');
 assert.equal(monitoringChoiceError(current,roles,days,[{...notes[0],kind:'preferred'}],'cm_m1',0,'A'),'');
 assert.deepEqual(readMonitoringOptions(undefined),{use_history:true,pairs:[]});
 assert.deepEqual(readMonitoringOptions({use_history:false,pairs:[null]}),{use_history:false,pairs:[]});
});
test('calendar pair information follows date scope and omits unfinished rows',()=>{
 const monthly={kind:'together',first:'A',second:'B',date:''};
 const daily={kind:'apart',first:'B',second:'C',date:days[1].jalali};
 const pairs=[monthly,daily,{...monthly,second:''},{...monthly,second:'A'}];
 assert.deepEqual(monitoringPairsForDate(pairs,days[0].jalali),[monthly]);
 assert.deepEqual(monitoringPairsForDate(pairs,days[1].jalali),[monthly,daily]);
 assert.deepEqual(monitoringPairsForDate([],days[1].jalali),[]);
});
test('pair settings preserve the chosen shift and normalize legacy cached names',()=>{
 const rule={kind:'together',first:'Old spelling',second:'B',date:''};
 let options=readMonitoringOptions({pairs:[rule]},name=>name==='Old spelling'?'Canonical':name);
 assert.equal(options.pairs[0].first,'Canonical');
 assert.equal(options.pairs[0].shift,'all');
 options=readMonitoringOptions({pairs:[{...rule,shift:'night'}]});
 assert.equal(options.pairs[0].shift,'night');
 assert.equal(pairShiftLabel(options.pairs[0]),'شب');
});
