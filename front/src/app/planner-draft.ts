import type { MonitoringOptions } from "./monitoring-plan";
export type PlannerPeriod = { year: number; month: number; day: number; count: number };
export type PlannerAssignments = Record<string, string[]>;
export type PlanSnapshot = { assignments: PlannerAssignments; notes: string[]; monitoring_options: MonitoringOptions; availability_version: number };
type WorkingPlan = { assignments: PlannerAssignments; notes: string[]; holidays: string[]; baseSavedAt: string | null; monitoringOptions?: MonitoringOptions; availabilityVersion?: number };

export function readLinkedSelection(search: string, teams: string[]): { team: string; period: PlannerPeriod } | null {
  const params = new URLSearchParams(search);
  const team = params.get("team") ?? "";
  const period = { year: Number(params.get("year")), month: Number(params.get("month")), day: Number(params.get("day")), count: Number(params.get("count")) };
  if (!teams.includes(team) || !Object.values(period).every(Number.isInteger)
    || period.year < 1300 || period.year > 1499 || period.month < 1 || period.month > 12
    || period.day < 1 || period.day > 31 || period.count < 1 || period.count > 31) return null;
  return { team, period };
}

export const plannerKey = (owner: string, team: string, period: PlannerPeriod) =>
  `oncall-plan:v1:${JSON.stringify([owner, team, period.year, period.month, period.day, period.count])}`;

export function completePlan(assignments: PlannerAssignments, roles: string[], count: number): boolean {
  return count > 0 && roles.length > 0 && roles.every((role) =>
    assignments[role]?.length === count && assignments[role].every((name) => typeof name === "string" && Boolean(name.trim())),
  );
}

export function matchingHolidays(left: string[], right: string[]): boolean {
  return JSON.stringify([...new Set(left)].sort()) === JSON.stringify([...new Set(right)].sort());
}

export function readWorkingPlan(key: string, savedAt: string | null, roles: string[], count: number, holidays: string[], availabilityVersion?: number): WorkingPlan | null {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const plan = JSON.parse(raw) as WorkingPlan;
    if (plan.baseSavedAt !== savedAt || !plan.assignments || typeof plan.assignments !== "object"
      || Object.keys(plan.assignments).length !== roles.length
      || !roles.every((role) => Array.isArray(plan.assignments[role]) && plan.assignments[role].length === count && plan.assignments[role].every((name) => typeof name === "string"))
      || !Array.isArray(plan.notes) || !plan.notes.every((note) => typeof note === "string")
      || !Array.isArray(plan.holidays) || !plan.holidays.every((date) => typeof date === "string")) {
      localStorage.removeItem(key);
      return null;
    }
    return { ...plan, notes: completePlan(plan.assignments, roles, count) && matchingHolidays(plan.holidays, holidays) && (availabilityVersion === undefined || (plan.availabilityVersion ?? 0) === availabilityVersion) ? plan.notes : [] };
  } catch { return null; }
}

export function writeWorkingPlan(key: string, plan: WorkingPlan): void {
  try { localStorage.setItem(key, JSON.stringify(plan)); } catch { /* Storage is optional; server Save remains available. */ }
}

export function removeWorkingPlan(key: string): void {
  try { localStorage.removeItem(key); } catch { /* Storage can be disabled. */ }
}

export function acknowledgeWorkingPlan(key: string, savedAt: string, submitted: PlanSnapshot): void {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return;
    const plan = JSON.parse(raw) as WorkingPlan;
    const snapshot = { assignments: plan.assignments, notes: plan.notes, monitoring_options: plan.monitoringOptions ?? {}, availability_version: plan.availabilityVersion ?? 0 };
    if (JSON.stringify(snapshot) === JSON.stringify(submitted)) removeWorkingPlan(key);
    else writeWorkingPlan(key, { ...plan, baseSavedAt: savedAt });
  } catch { /* Preserve work when storage is unavailable. */ }
}

export function readPlannerSelection(owner: string, defaults: PlannerPeriod, teams: string[]): { team: string; period: PlannerPeriod } | null {
  try {
    const selection = JSON.parse(sessionStorage.getItem(`oncall-selection:v1:${owner}`) || "null");
    const period = selection?.period;
    if (selection?.defaults !== JSON.stringify(defaults) || !teams.includes(selection.team) || !period
      || ![period.year, period.month, period.day, period.count].every(Number.isInteger)
      || period.year < 1300 || period.year > 1499 || period.month < 1 || period.month > 12
      || period.day < 1 || period.day > 31 || period.count < 1 || period.count > 31) return null;
    return { team: selection.team, period };
  } catch { return null; }
}

export function writePlannerSelection(owner: string, team: string, period: PlannerPeriod, defaults: PlannerPeriod): void {
  try { sessionStorage.setItem(`oncall-selection:v1:${owner}`, JSON.stringify({ team, period, defaults: JSON.stringify(defaults) })); } catch { /* Optional tab-local navigation state. */ }
}
