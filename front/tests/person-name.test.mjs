import assert from 'node:assert/strict';
import {test} from 'node:test';
import {normalizePersonName} from '../src/app/person-name.ts';

test('names use Unicode normalization and backend aliases without merging unrelated names',()=>{
 const aliases={'کاربرآزمایشی':'کاربر آزمایشی'};
 for(const value of ['كاربرآزمايشي','کاربر آزمایشی','\u200fكاربر\u200c   آزمايشي\u200e'])assert.equal(normalizePersonName(value,aliases),'کاربر آزمایشی');
 assert.equal(normalizePersonName('  علي  رضايي  '),'علی رضایی');
 assert.notEqual(normalizePersonName('علی رضا'),normalizePersonName('علیرضا'));
});
