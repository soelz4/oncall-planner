export type PairRule = { kind: "together" | "apart"; first: string; second: string; date: string; shift: "all" | "morning" | "night" };
export type MonitoringOptions = { use_history: boolean; pairs: PairRule[] };
export const defaultMonitoringOptions = (): MonitoringOptions => ({ use_history: true, pairs: [] });
export function readMonitoringOptions(value: Partial<MonitoringOptions> | undefined, normalize = (name: string) => name): MonitoringOptions {
  return { use_history: value?.use_history !== false, pairs: Array.isArray(value?.pairs) ? value.pairs.filter(rule => rule && (rule.kind === "together" || rule.kind === "apart") && typeof rule.first === "string" && typeof rule.second === "string" && typeof rule.date === "string").map(rule => ({ ...rule, first: normalize(rule.first), second: normalize(rule.second), shift: rule.shift === "morning" || rule.shift === "night" ? rule.shift : "all" })) : [] };
}
export const pairShiftLabel = (rule: PairRule) => rule.shift === "morning" ? "صبح" : rule.shift === "night" ? "شب" : "هر دو شیفت";
export function monitoringPairsForDate(pairs: PairRule[], date: string): PairRule[] {
  return pairs.filter(rule => rule.first && rule.second && rule.first !== rule.second && (!rule.date || rule.date === date));
}
export function monitoringChoiceError(
  assignments: Record<string, string[]>, roles: { id: string; shift: string }[], days: { jalali: string }[],
  notes: { member_name: string; date: string; shift: string; deleted_at: string | null; kind?: string }[],
  role: string, index: number, name: string,
): string {
  if (!name) return "";
  const shift = roles.find(value => value.id === role)?.shift;
  if (roles.some(value => value.id !== role && assignments[value.id]?.[index] === name)) return "هر همکار در هر روز فقط یک شیفت می‌تواند داشته باشد.";
  if (roles.some(value => value.shift === "night" && assignments[value.id]?.[index - 1] === name)
    || (shift === "night" && roles.some(value => assignments[value.id]?.[index + 1] === name))) return "پس از شیفت شب، روز بعد باید کاملاً استراحت باشد؛ ابتدا شیفت متعارض را پاک کنید.";
  if (notes.some(note => (note.kind ?? "unavailable") === "unavailable" && !note.deleted_at && note.member_name === name && note.date === days[index]?.jalali && (!note.shift || note.shift === "all" || note.shift === shift))) return "این همکار در شیفت انتخاب‌شده عدم آنکالی دارد.";
  return "";
}
