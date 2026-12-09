"use client";

import type { MonitoringOptions, PairRule } from "./monitoring-plan";

type Props = { options: MonitoringOptions; people: { value: string; label: string; groupLabel?: string }[]; days: { jalali: string; label: string }[]; disabled: boolean; onChange: (value: MonitoringOptions) => void };
export default function MonitoringSettings({ options, people, days, disabled, onChange }: Props) {
  function change(index: number, values: Partial<PairRule>) {
    onChange({ ...options, pairs: options.pairs.map((rule, position) => position === index ? { ...rule, ...values } : rule) });
  }
  return <details className="monitoring-settings">
    <summary>تنظیمات چیدمان مانیتورینگ</summary>
    <div className="monitoring-settings-body">
      <label className="monitoring-history-toggle"><input type="checkbox" checked={options.use_history} disabled={disabled} onChange={event => onChange({ ...options, use_history: event.target.checked })} />استفاده از سابقهٔ دوره‌های قبل</label>
      <p>پس از شیفت شب، روز بعد کاملاً استراحت است. خاموش‌کردن سابقه این قانون را تغییر نمی‌دهد.</p>
      {([['together', 'کنار هم بودن'], ['apart', 'کنار هم نبودن']] as const).map(([kind, label]) => <section className="monitoring-pair-group" key={kind}>
        <div className="monitoring-pair-heading"><strong>{label}</strong><button type="button" className="monitoring-rule-icon" aria-label={`افزودن قانون ${label}`} title={`افزودن قانون ${label}`} disabled={disabled} onClick={() => onChange({ ...options, pairs: [...options.pairs, { kind, first: '', second: '', date: '', shift: 'all' }] })}>+</button></div>
        {options.pairs.map((rule, index) => rule.kind === kind && <div className="monitoring-pair-row" key={index}>
          <label><span>همکار اول</span><select aria-label={`${label}: همکار اول ${index + 1}`} disabled={disabled} value={rule.first} onChange={event => change(index, { first: event.target.value })}><option value="">انتخاب همکار</option>{people.map(person => <option key={person.value} value={person.value} disabled={person.value === rule.second}>{person.label}{person.groupLabel && ` · ${person.groupLabel}`}</option>)}</select></label>
          <label><span>همکار دوم</span><select aria-label={`${label}: همکار دوم ${index + 1}`} disabled={disabled} value={rule.second} onChange={event => change(index, { second: event.target.value })}><option value="">انتخاب همکار</option>{people.map(person => <option key={person.value} value={person.value} disabled={person.value === rule.first}>{person.label}{person.groupLabel && ` · ${person.groupLabel}`}</option>)}</select></label>
          <label><span>بازه</span><select aria-label={`${label}: بازه ${index + 1}`} disabled={disabled} value={rule.date} onChange={event => change(index, { date: event.target.value })}><option value="">کل دوره</option>{days.map(day => <option key={day.jalali} value={day.jalali}>{day.label}</option>)}</select></label>
          <label><span>شیفت</span><select aria-label={`${label}: شیفت ${index + 1}`} disabled={disabled} value={rule.shift} onChange={event => change(index, { shift: event.target.value as PairRule["shift"] })}><option value="all">هر دو شیفت</option><option value="morning">صبح</option><option value="night">شب</option></select></label>
          <button type="button" className="monitoring-rule-icon" aria-label={`حذف قانون ${index + 1}`} disabled={disabled} onClick={() => onChange({ ...options, pairs: options.pairs.filter((_, position) => index !== position) })}>×</button>
        </div>)}
      </section>)}
      <p>قانون فقط برای شیفت انتخاب‌شده است. در روز مشخص، «کنار هم بودن» حضور مشترک را الزامی می‌کند؛ با «هر دو شیفت»، صبح یا شب مشترک انتخاب می‌شود. در کل دوره، قانون در همهٔ نوبت‌های شیفت انتخاب‌شده اعمال می‌شود.</p>
    </div>
  </details>;
}
