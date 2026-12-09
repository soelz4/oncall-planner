import assert from 'node:assert/strict';
import {test} from 'node:test';
import {sortReportRows} from '../src/app/report-sort.ts';
const row=(name,total,holiday,morning,night,people=[])=>({name,totals:{total,holiday,morning,night,l1:morning,l2:night},people});
test('report columns sort numerically in either direction without mutating the source',()=>{
 const rows=[row('ب',10,2,5,5,[1,2]),row('الف',3,3,1,2,[1]),row('ج',20,1,10,10,[1,2,3])];
 for(const key of ['total','holiday','regular','morning','night','l1','l2','people']){
  const asc=sortReportRows(rows,{column:key,direction:'asc'}),desc=sortReportRows(rows,{column:key,direction:'desc'});
  assert.deepEqual(asc.map(r=>r.name),desc.map(r=>r.name).reverse());
 }
 assert.deepEqual(rows.map(r=>r.name),['ب','الف','ج']);
 assert.deepEqual(sortReportRows(rows,{column:'name',direction:'asc'}).map(r=>r.name),['الف','ب','ج']);
});
