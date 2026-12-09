"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { defaultMonitoringOptions, monitoringChoiceError, monitoringPairsForDate, pairShiftLabel, readMonitoringOptions, type MonitoringOptions } from "./monitoring-plan";
import { normalizePersonName } from "./person-name";
import { dayRequestUsage } from "./day-request-quota";
import { ownMemberNames, ownOncallDays } from "./personal-oncall";
import { createPortal, flushSync } from "react-dom";
import Link from "next/link";
import MonitoringSettings from "./monitoring-settings";
import { useAuth } from "./auth-provider";
import HoverLogo from "./hover-logo";
import CalendarZodiac from "./calendar-zodiac";
import ConfirmDialog from "./confirm-dialog";
import ThemeToggle from "./theme-toggle";
import NotificationBell from "./notification-bell";
import ProfileMenu from "./profile-menu";
import { useDialog } from "./use-dialog";
import { useDataRefresh } from "./use-data-refresh";
import { acknowledgeWorkingPlan, plannerKey, readLinkedSelection, readPlannerSelection, readWorkingPlan, removeWorkingPlan, writePlannerSelection, writeWorkingPlan, type PlanSnapshot } from "./planner-draft";


type Role = string;
type PlanningMode = "planner" | "excel";
type AvailabilityKind = "unavailable" | "preferred";
type SidebarTab = "history" | "requests" | "availability" | "preferred";
type Member = { id: string; firstName: string; lastName: string; countryCode: string; phone: string; email: string; isAdmin: boolean };
type MemberGroup = { id: string; label: string; participates?: boolean };
type AssignmentRole = { id: string; group: string; shift: "oncall" | "morning" | "night"; label: string };
type TeamSchema = { kind: "layers" | "monitoring"; member_groups: MemberGroup[]; assignment_roles: AssignmentRole[] };
type Team = { id: string; name: string; world: string; schema: TeamSchema };

type Person = {
  value: string;
  label: string;
  groupLabel?: string;
};

type CalendarDay = {
  jalali: string;
  label: string;
  excel_day: number;
  excel_weekday: string;
  is_holiday: boolean;
  holiday_reason?: string | null;
  is_today?: boolean;
  is_past?: boolean;
};

type Calendar = {
  title: string;
  days: CalendarDay[];
  holidays: string[];
  period_year: number;
  period_month: number;
  submission_closed: boolean;
};

type Period = {
  year: number;
  month: number;
  day: number;
  count: number;
};

type Assignments = Record<Role, string[]>;

type AppData = {
  name_aliases?: Record<string, string>;
  defaults: Period;
  calendar: Calendar;
  months: [number, string][];
  period_months: [number, string][];
  users: Record<Role, Person[]>;
  assignments: Assignments;
  team_id: string;
  teams: Team[];
};

type Suggestion = {
  assignments: Assignments;
  notes: string[];
  availability_version: number;
};

type SavedDraft = { updated_at: string; notes?: string[]; availability_version?: number; assignments?: Assignments; monitoring_options?: MonitoringOptions };

type HistoryItem = {
  id: number;
  title: string;
  start: string;
  period_year: number;
  period_month: number;
  count: number;
  revision: number;
  created_at: string;
  xlsx_download_url: string;
  pdf_download_url: string;
  xlsx_filename: string;
  pdf_filename: string;
};

type RequestItem = {
  id: number;
  team_id: string;
  team_name: string;
  title: string;
  start: string;
  period_year: number;
  period_month: number;
  count: number;
  status: "pending" | "approved" | "rejected" | "completed" | "deleted" | "superseded";
  revision: number;
  submission_closed: boolean;
  requester_name: string;
  requester_email: string;
  created_at: string;
  review_note: string;
  holiday_count: number;
  download_url: string;
  xlsx_filename: string;
  source: "planner" | "excel";
};
type RequestEvent = { id: number; type: string; actor_name: string; note: string; created_at: string };

type AvailabilityNote = {
  id: number;
  team_id: string;
  team_name: string;
  member_name: string;
  year: number;
  month: number;
  day: number;
  date: string;
  shift: "all" | "morning" | "night";
  kind: AvailabilityKind;
  availability_version?: number;
  description: string;
  created_by_name: string;
  created_at: string;
  deleted_at: string | null;
  is_expired: boolean;
  can_delete: boolean;
};

type AvailabilityDraft = {
  shift: "all" | "morning" | "night";
  memberName: string;
  year: number;
  month: number;
  day: number;
  description: string;
};

type Confirmation = { title: string; description: string; confirmLabel: string; action: () => Promise<void> };
type CalendarMenu = { day: CalendarDay; x: number; y: number };
type DayAssignmentDraft = { day: CalendarDay; values: Record<Role, string> };

const numberFormatter = new Intl.NumberFormat("fa-IR", { useGrouping: false });
const emptyAssignments = (roles: AssignmentRole[], count: number): Assignments => Object.fromEntries(
  roles.map((role) => [role.id, Array(count).fill("")]),
);

function assignmentUsers(schema: TeamSchema, memberGroups: Record<string, Member[]>): Record<string, Person[]> {
  const people = (groups: string[]) => Array.from(new Map(groups.flatMap(group => (memberGroups[group] ?? [])
    .filter(member => memberName(member)).map(member => [memberName(member), { value: memberName(member), label: memberName(member), groupLabel: schema.kind === "monitoring" ? schema.member_groups.find(value => value.id === group)?.label : undefined }] as const))).values());
  const all = schema.kind === "monitoring" ? people(Array.from(new Set(schema.assignment_roles.map(role => role.group)))) : [];
  return Object.fromEntries(schema.assignment_roles.map(role => [role.id, schema.kind === "monitoring" ? all : people([role.group])]));
}

function parsePersianNumber(value: string): number {
  const normalized = value.replace(/[۰-۹]/g, (digit) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(digit)))
    .replace(/[٠-٩]/g, (digit) => String("٠١٢٣٤٥٦٧٨٩".indexOf(digit)));
  const parsed = Number(normalized.replace(/[^0-9]/g, ""));
  return Number.isFinite(parsed) ? parsed : 0;
}

function formatJalali(value: string): string {
  return value.split("/").map((part) => numberFormatter.format(Number(part))).join("/");
}

function formatClock(value: string): string {
  return new Date(value).toLocaleTimeString("fa-IR", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

function periodFilename(calendar: Calendar, extension: string, teamName: string): string {
  return `شیفت آنکال ${calendar.title} - ${teamName}.${extension}`;
}

function fileSize(bytes: number): string {
  return bytes < 1024 * 1024
    ? `${numberFormatter.format(Math.max(1, Math.round(bytes / 1024)))} کیلوبایت`
    : `${new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 }).format(bytes / (1024 * 1024))} مگابایت`;
}

function membersFromUsers(users: Person[]): Member[] {
  return users.map((person, index) => {
    const parts = person.label.trim().split(/\s+/);
    return { id: `${person.value}-${index}`, firstName: parts.shift() ?? "", lastName: parts.join(" "), countryCode: "+98", phone: "", email: "", isAdmin: false };
  });
}

function memberName(member: Member): string {
  return normalizePersonName(`${member.firstName} ${member.lastName}`);
}

const personOptionLabel = (person: Person) => person.groupLabel ? `${person.label} · ${person.groupLabel}` : person.label;

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "خطایی رخ داد. دوباره تلاش کنید.";
}

async function responseError(response: Response, fallback: string): Promise<Error> {
  try {
    const payload = (await response.json()) as { detail?: string };
    return new Error(payload.detail || fallback);
  } catch {
    return new Error(fallback);
  }
}

function planningPayload(period: Period, teamId: string, holidays: string[], users: Record<Role, Person[]>) {
  return {
    ...period,
    team_id: teamId,
    holidays,
    users: Object.fromEntries(Object.entries(users).map(([role, people]) => [role, people.map((person) => person.value)])),
  };
}

function AssignmentIcon() {
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="3" /><path d="M5 20v-2a7 7 0 0 1 14 0v2" /></svg>;
}

function fitCalendarTooltips(anchor: HTMLElement) {
  for (const tooltip of anchor.querySelectorAll<HTMLElement>(".availability-day-tooltip")) {
    tooltip.style.display = "grid";
    tooltip.style.setProperty("--tooltip-offset-x", "0px");
    tooltip.style.setProperty("--tooltip-offset-y", "0px");
    const bounds = tooltip.getBoundingClientRect();
    const width = document.documentElement.clientWidth;
    const offset = bounds.left < 12 ? 12 - bounds.left : Math.min(0, width - 12 - bounds.right);
    tooltip.style.setProperty("--tooltip-offset-x", `${offset}px`);
    if (tooltip.classList.contains("pair-day-tooltip")) {
      const vertical = Math.min(Math.max(0, bounds.bottom - window.innerHeight + 12), Math.max(0, bounds.top - 12));
      tooltip.style.setProperty("--tooltip-offset-y", `${vertical}px`);
    }
    const marker = tooltip.parentElement?.getBoundingClientRect();
    if (marker) {
      const arrow = bounds.right + offset - (marker.left + marker.width / 2) - 4.5;
      tooltip.style.setProperty("--tooltip-arrow-offset", `${Math.max(8, Math.min(bounds.width - 17, arrow))}px`);
    }
    tooltip.style.removeProperty("display");
  }
}

function ScheduleTable({
  role,
  roleLabel,
  calendar,
  users,
  assignments,
  onChange,
  readOnly = false,
}: {
  role: Role;
  roleLabel: string;
  calendar: Calendar;
  users: Person[];
  assignments: string[];
  onChange: (index: number, value: string) => void;
  readOnly?: boolean;
}) {
  const selected = assignments.slice(0, calendar.days.length).filter(Boolean).length;
  const complete = selected === calendar.days.length;
  const dayCounts = new Map<string, number>();
  for (const name of assignments.slice(0, calendar.days.length)) {
    if (name) dayCounts.set(name, (dayCounts.get(name) ?? 0) + 1);
  }

  return (
    <article className={`table-card ${role}-card${readOnly ? " read-only" : ""}`} aria-readonly={readOnly}>
      <div className="table-card-header">
        <div>
          <span className="role-kicker">برنامه آنکال</span>
          <h3>{roleLabel}</h3>
        </div>
        <div className="table-card-status">
          {readOnly && <span className="read-only-badge" title="فقط مدیر تیم و مدیر سامانه می‌توانند برنامه را تغییر دهند"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="2" /><path d="M8 10V7a4 4 0 0 1 8 0v3" /></svg><span>فقط مشاهده</span></span>}
          <span className={`progress-pill${complete ? " complete" : ""}`}>
            {numberFormatter.format(selected)} از {numberFormatter.format(calendar.days.length)}
          </span>
        </div>
      </div>
      <div className="workload-strip" aria-label={`تعداد روزهای اعضای ${role.toUpperCase()}`}>
        {users.map((person) => (
          <span className="workload-person" key={person.value} title={person.label}>
            <span>{person.label}</span>
            <b>{numberFormatter.format(dayCounts.get(person.value) ?? 0)} روز</b>
          </span>
        ))}
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th scope="col">روز</th><th scope="col">همکار</th></tr>
          </thead>
          <tbody>
            {calendar.days.map((day, index) => {
              const value = users.some((person) => person.value === assignments[index])
                ? assignments[index]
                : "";
              return (
                <tr key={day.jalali}>
                  <td className="date-cell">
                    <strong>{day.label}</strong>
                    <span>{formatJalali(day.jalali)}</span>
                  </td>
                  <td>
                    <select
                      className={`assignment-select${value ? " assigned" : ""}`}
                      aria-label={`انتخاب مسئول ${role.toUpperCase()} برای ${day.label}`}
                      value={value}
                      disabled={readOnly}
                      onChange={(event) => onChange(index, event.target.value)}
                    >
                      <option value="">انتخاب همکار</option>
                      {users.map((person) => (
                        <option key={person.value} value={person.value}>{personOptionLabel(person)}</option>
                      ))}
                    </select>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </article>
  );
}

function MonitoringScheduleTable({
  calendar,
  schema,
  users,
  assignments,
  onChange,
  readOnly,
  onSave,
  saving,
  options,
  onOptionsChange,
  busy,
}: {
  calendar: Calendar;
  schema: TeamSchema;
  users: Record<string, Person[]>;
  assignments: Assignments;
  onChange: (role: string, index: number, value: string) => void;
  readOnly: boolean;
  onSave: () => void;
  saving: boolean;
  options: MonitoringOptions;
  onOptionsChange: (value: MonitoringOptions) => void;
  busy: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const expandButton = useRef<HTMLButtonElement | null>(null);
  const tablePosition = useRef<HTMLDivElement | null>(null);
  const tableScroll = useRef<HTMLDivElement | null>(null);
  const tableElement = useRef<HTMLElement | null>(null);
  const positionHeight = useRef(0);
  const transition = useRef<ViewTransition | null>(null);
  useDialog(expanded ? '[aria-labelledby="monitoring-editor-title"]' : null, () => changeExpanded(false));
  useEffect(() => {
    if (expanded) return () => expandButton.current?.focus({ preventScroll: true });
  }, [expanded]);
  useEffect(() => () => transition.current?.skipTransition(), []);

  function changeExpanded(next: boolean) {
    transition.current?.skipTransition();
    const top = tableScroll.current?.scrollTop ?? 0;
    const left = tableScroll.current?.scrollLeft ?? 0;
    if (next) positionHeight.current = tablePosition.current?.getBoundingClientRect().height ?? 0;
    const update = () => {
      flushSync(() => setExpanded(next));
      tableScroll.current?.scrollTo({ top, left, behavior: "instant" });
    };
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (document.startViewTransition && !reducedMotion) {
      const current = document.startViewTransition(update);
      transition.current = current;
      void current.ready.catch(() => {});
      void current.finished.finally(() => {
        if (transition.current === current) transition.current = null;
      }).catch(() => {});
    } else {
      update();
      if (!reducedMotion) tableElement.current?.animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: 180, easing: "ease-out" });
    }
  }
  const shifts = (["morning", "night"] as const).map((shift) => ({
    id: shift,
    label: shift === "morning" ? "شیفت صبح" : "شیفت شب",
    roles: schema.assignment_roles.filter((role) => role.shift === shift),
  }));
  const shiftCounts = new Map<string, Map<string, number>>(
    shifts.map((shift) => [shift.id, new Map<string, number>()]),
  );
  for (const role of schema.assignment_roles) {
    for (const name of (assignments[role.id] ?? []).slice(0, calendar.days.length)) {
      if (name) {
        const counts = shiftCounts.get(role.shift);
        counts?.set(name, (counts?.get(name) ?? 0) + 1);
      }
    }
  }

  const table = (
    <article ref={tableElement} className={`table-card monitoring-table-card${readOnly ? " read-only" : ""}${expanded ? " monitoring-expanded" : ""}`} aria-readonly={readOnly} role={expanded ? "dialog" : undefined} aria-modal={expanded || undefined} aria-labelledby="monitoring-editor-title">
      <div className="table-card-header">
        <div><span className="role-kicker">برنامه مانیتورینگ</span><h3 id="monitoring-editor-title">صبح و شب</h3></div>
        <div className="monitoring-editor-actions">
          {readOnly && <span className="read-only-badge"><span>فقط مشاهده</span></span>}
          {expanded && !readOnly && <button className="save-draft-button" type="button" disabled={saving} onClick={onSave}>{saving ? "در حال ذخیره…" : "ذخیره برنامه"}</button>}
          <button className="monitoring-expand-button" type="button" ref={expandButton} aria-expanded={expanded} aria-label={expanded ? "خروج از تمام‌صفحه" : "نمایش تمام‌صفحه"} title={expanded ? "خروج از تمام‌صفحه" : "نمایش تمام‌صفحه"} onClick={() => changeExpanded(!expanded)}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d={expanded ? "M9 3v6H3m12-6v6h6M9 21v-6H3m12 6v-6h6" : "M9 3H3v6m12-6h6v6M3 15v6h6m12-6v6h-6"} /></svg>
          </button>
        </div>
      </div>
      {!readOnly && <MonitoringSettings options={options} people={Array.from(new Map(Object.values(users).flat().map(person => [person.value, person])).values())} days={calendar.days} disabled={busy} onChange={onOptionsChange} />}
      <div className="monitoring-workload" aria-label="تعداد شیفت اعضای مانیتورینگ">
        {shifts.map((shift) => {
          const people = Array.from(new Map(
            shift.roles.flatMap((role) => users[role.id] ?? []).map((person) => [person.value, person]),
          ).values());
          const counts = shiftCounts.get(shift.id) ?? new Map<string, number>();
          return (
            <section className={`monitoring-workload-group ${shift.id}`} key={shift.id}>
              <div className="monitoring-workload-heading"><span className="monitoring-shift-dot" aria-hidden="true" /><strong>{shift.label}</strong><small>{numberFormatter.format(people.length)} عضو</small></div>
              <div className="monitoring-workload-people">
                {people.map((person) => <span className="workload-person" key={person.value} title={person.label}><span>{person.label}</span><b>{numberFormatter.format(counts.get(person.value) ?? 0)} شیفت</b></span>)}
              </div>
            </section>
          );
        })}
      </div>
      <div className="table-wrap monitoring-table-wrap" ref={tableScroll}>
        <table className="monitoring-schedule-table">
          <thead><tr><th scope="col">روز</th>{shifts.map((shift) => <th className={`monitoring-shift-header ${shift.id}`} key={shift.id} scope="col">{shift.label}</th>)}</tr></thead>
          <tbody>
            {calendar.days.map((day, index) => (
              <tr key={day.jalali}>
                <td className="date-cell"><strong>{day.label}</strong><span>{formatJalali(day.jalali)}</span></td>
                {shifts.map((shift) => (
                  <td className={`monitoring-shift-cell ${shift.id}`} key={shift.id}>
                    <div className="monitoring-shift-grid">
                      {shift.roles.map((role) => {
                        const value = (users[role.id] ?? []).some((person) => person.value === assignments[role.id]?.[index]) ? assignments[role.id][index] : "";
                        return <label key={role.id}><span>{role.label}</span><select className={`assignment-select${value ? " assigned" : ""}`} value={value} disabled={readOnly} onChange={(event) => onChange(role.id, index, event.target.value)}><option value="">انتخاب همکار</option>{(users[role.id] ?? []).map((person) => <option key={person.value} value={person.value}>{personOptionLabel(person)}</option>)}</select></label>;
                      })}
                    </div>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </article>
  );
  return <div className="monitoring-table-position" ref={tablePosition} style={expanded ? { height: positionHeight.current } : undefined}>{expanded ? createPortal(table, document.body) : table}</div>;
}

export default function Home() {
  const { ready: authReady, authFetch, profile } = useAuth();
  const [data, setData] = useState<AppData | null>(null);
  const [period, setPeriod] = useState<Period | null>(null);
  const [calendar, setCalendar] = useState<Calendar | null>(null);
  const [assignments, setAssignments] = useState<Assignments>({});
  const [fileState, setFileState] = useState<"ready" | "loading" | "error">("loading");
  const [fileMessage, setFileMessage] = useState("در حال بارگذاری اطلاعات اولیه…");
  const [planningMode, setPlanningMode] = useState<PlanningMode>("planner");
  const [uploadedWorkbook, setUploadedWorkbook] = useState<File | null>(null);
  const [uploadDragging, setUploadDragging] = useState(false);
  const [uploadSubmitting, setUploadSubmitting] = useState(false);
  const [templateDownloading, setTemplateDownloading] = useState(false);
  const [calendarError, setCalendarError] = useState("");
  const [loadingCalendar, setLoadingCalendar] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [suggesting, setSuggesting] = useState(false);
  const [teamId, setTeamId] = useState("infra");
  const [membersOpen, setMembersOpen] = useState(false);
  const [members, setMembers] = useState<Record<Role, Member[]>>({});
  const [memberRole, setMemberRole] = useState<Role>("");
  const [holidays, setHolidays] = useState<string[]>([]);
  const [fairnessNotes, setFairnessNotes] = useState<string[]>([]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarTab, setSidebarTab] = useState<SidebarTab>("history");
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyItems, setHistoryItems] = useState<HistoryItem[]>([]);
  const [requestsOpen, setRequestsOpen] = useState(false);
  const [requestsLoading, setRequestsLoading] = useState(false);
  const [requestItems, setRequestItems] = useState<RequestItem[]>([]);
  const linkedRequestScrolled = useRef(false);
  useEffect(() => {
    const id = Number(new URLSearchParams(window.location.search).get("request"));
    if (!linkedRequestScrolled.current && requestItems.some((item) => item.id === id)) {
      linkedRequestScrolled.current = true;
      document.getElementById(`request-${id}`)?.scrollIntoView({ block: "center" });
    }
  }, [requestItems]);
  const [requestSubmitting, setRequestSubmitting] = useState(false);
  const [requestFlowId, setRequestFlowId] = useState<number | null>(null);
  const [requestFlow, setRequestFlow] = useState<Record<number, RequestEvent[]>>({});
  const [requestFlowLoading, setRequestFlowLoading] = useState<number | null>(null);
  const requestFlowRequest = useRef(0);
  const [rejection, setRejection] = useState<{ id: number; reason: string } | null>(null);
  const [rejectionSubmitting, setRejectionSubmitting] = useState(false);
  const [approvalId, setApprovalId] = useState<number | null>(null);
  const [approvalSubmitting, setApprovalSubmitting] = useState(false);
  const [availabilityNotes, setAvailabilityNotes] = useState<AvailabilityNote[]>([]);
  const [availabilityVersion, setAvailabilityVersion] = useState(0);
  const availabilityContext = useRef({ team: teamId, version: 0 });
  if (availabilityContext.current.team !== teamId) availabilityContext.current = { team: teamId, version: 0 };
  const [availabilityLoading, setAvailabilityLoading] = useState(false);
  const [availabilitySubmitting, setAvailabilitySubmitting] = useState(false);
  const [dayRequestLimit, setDayRequestLimit] = useState(4);
  const [availabilityFormOpen, setAvailabilityFormOpen] = useState(false);
  const [availabilityDraft, setAvailabilityDraft] = useState<AvailabilityDraft>({ shift: "all", memberName: "", year: 1405, month: 1, day: 1, description: "" });
  const [calendarMenu, setCalendarMenu] = useState<CalendarMenu | null>(null);
  const [dayAssignment, setDayAssignment] = useState<DayAssignmentDraft | null>(null);
  const [updatingHoliday, setUpdatingHoliday] = useState(false);
  const [draftSaving, setDraftSaving] = useState(false);
  const [draftDirty, setDraftDirty] = useState(false);
  const [monitoringOptions, setMonitoringOptions] = useState<MonitoringOptions>(defaultMonitoringOptions);
  const [draftSavedAt, setDraftSavedAt] = useState<string | null>(null);
  const [loadedDraftKey, setLoadedDraftKey] = useState("");
  const [toast, setToast] = useState("");
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null);
  const [confirmationBusy, setConfirmationBusy] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const uploadInput = useRef<HTMLInputElement | null>(null);
  const membersRequest = useRef(0);
  const historyRequest = useRef(0);
  const requestsRequest = useRef(0);
  const availabilityRequest = useRef<Record<string, number>>({});
  const countTouched = useRef(false);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const currentTeam = data?.teams.find((team) => team.id === teamId);
  const schema = currentTeam?.schema;
  const assignmentRoles = schema?.assignment_roles ?? [];
  const hasSecondLayer = schema?.kind === "layers" && assignmentRoles.length > 1;
  const isMonitoring = schema?.kind === "monitoring";
  const canManageTeam = profile.isAdmin || profile.adminTeams.includes(teamId);
  const cacheOwner = profile.subject || profile.email.trim().toLowerCase();
  const workingKey = period ? plannerKey(cacheOwner, teamId, period) : "";
  const activeWorkingKey = useRef(workingKey);
  activeWorkingKey.current = workingKey;
  const currentPlan = useRef({ assignments, notes: fairnessNotes, monitoring_options: monitoringOptions, availability_version: availabilityVersion });
  currentPlan.current = { assignments, notes: fairnessNotes, monitoring_options: monitoringOptions, availability_version: availabilityVersion };
  const currentUi = useRef({ teamId, draftDirty, draftSaving, membersOpen, dayAssignment, loadingCalendar, sidebarTab });
  currentUi.current = { teamId, draftDirty, draftSaving, membersOpen, dayAssignment, loadingCalendar, sidebarTab };
  const availabilityKind: AvailabilityKind = sidebarTab === "preferred" ? "preferred" : "unavailable";
  const availabilityLabel = availabilityKind === "preferred" ? "درخواست آنکالی" : "درخواست عدم آنکالي";
  const listedAvailability = availabilityNotes.filter(note => (note.kind ?? "unavailable") === availabilityKind);
  const availabilityUsage = dayRequestUsage(availabilityNotes, teamId, availabilityDraft.memberName, availabilityKind, availabilityDraft, name => normalizePersonName(name, data?.name_aliases));
  const availabilityLimitReached = availabilityUsage.used >= dayRequestLimit && !availabilityUsage.includesDate;
  const teams = data?.teams;
  function acceptAvailabilityVersion(value: number) {
    availabilityContext.current.version = Math.max(value, availabilityContext.current.version);
    setAvailabilityVersion(availabilityContext.current.version);
    return availabilityContext.current.version;
  }

  const activeDialog = confirmation ? "confirm-dialog-title"
    : approvalId !== null ? "approval-title"
    : rejection ? "rejection-title"
    : dayAssignment ? "day-assignment-title"
    : membersOpen ? "members-title"
    : sidebarOpen ? sidebarTab === "history" ? "history-title" : sidebarTab === "requests" ? "requests-title" : "availability-title"
    : null;
  useDialog(activeDialog ? `[aria-labelledby="${activeDialog}"]` : null, () => {
    if (confirmation) { if (!confirmationBusy) setConfirmation(null); }
    else if (approvalId !== null) { if (!approvalSubmitting) setApprovalId(null); }
    else if (rejection) { if (!rejectionSubmitting) setRejection(null); }
    else if (dayAssignment) setDayAssignment(null);
    else if (membersOpen) setMembersOpen(false);
    else { setSidebarOpen(false); setHistoryOpen(false); setRequestsOpen(false); }
  });

  const showToast = useCallback((message: string) => {
    setToast(message);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(""), 4500);
  }, []);

  const closeConfirmation = useCallback(() => {
    if (!confirmationBusy) setConfirmation(null);
  }, [confirmationBusy]);

  async function runConfirmation() {
    if (!confirmation || confirmationBusy) return;
    setConfirmationBusy(true);
    try {
      await confirmation.action();
      setConfirmation(null);
    } finally {
      setConfirmationBusy(false);
    }
  }

  const applyData = useCallback((payload: AppData) => {
    const allowedTeams = payload.teams.map((team) => team.id);
    const selection = readLinkedSelection(window.location.search, allowedTeams)
      ?? (cacheOwner ? readPlannerSelection(cacheOwner, payload.defaults, allowedTeams) : null);
    const selectedTeam = selection?.team ?? payload.team_id;
    const initialSchema = payload.teams.find((team) => team.id === selectedTeam)?.schema;
    if (!initialSchema) throw new Error("ساختار تیم در دسترس نیست.");
    const initialUsers = selectedTeam === payload.team_id ? payload.users : {};
    const savedMembers = Object.fromEntries(initialSchema.member_groups.map((group) => {
      const sourceRole = initialSchema.assignment_roles.find((role) => role.group === group.id)?.id;
      return [group.id, membersFromUsers(sourceRole ? initialUsers[sourceRole] ?? [] : [])];
    }));
    const savedUsers = Object.fromEntries(initialSchema.assignment_roles.map((role) => [role.id, initialUsers[role.id] ?? []]));
    setData({ ...payload, users: savedUsers });
    setPeriod(selection?.period ?? payload.defaults);
    setCalendar(payload.calendar);
    setAssignments(emptyAssignments(initialSchema.assignment_roles, payload.calendar.days.length));
    setTeamId(selectedTeam);
    setMembers(savedMembers);
    setMemberRole(initialSchema.member_groups[0]?.id ?? "");
    setHolidays(payload.calendar.holidays);
    setDraftDirty(false);
    setDraftSavedAt(null);
    setLoadedDraftKey("");
    countTouched.current = false;
    setFairnessNotes([]);
    setCalendarError("");
    return selectedTeam;
  }, [cacheOwner]);

  useEffect(() => {
    if (!authReady) return;
    const controller = new AbortController();
    void (async () => {
      setFileState("loading");
      setFileMessage("در حال بارگذاری اطلاعات اولیه…");
      try {
        const response = await authFetch("/api/config", { cache: "no-store", signal: controller.signal });
        if (!response.ok) throw await responseError(response, "دریافت اطلاعات اولیه انجام نشد.");
        const payload = (await response.json()) as AppData;
        if (controller.signal.aborted) return;
        const selectedTeam = applyData(payload);
        void loadMembersFromDb(selectedTeam);
        void loadAvailabilityNotes(selectedTeam);
        if (new URLSearchParams(window.location.search).get("tab") === "requests") void loadRequests(selectedTeam);
        setFileState("ready");
        setFileMessage("اطلاعات تیم و قالب‌های آماده بارگذاری شد.");
      } catch (error) {
        if (controller.signal.aborted) return;
        setFileState("error");
        setFileMessage(errorMessage(error));
      }
    })();
    return () => controller.abort();
  }, [applyData, authFetch, authReady, reloadKey]);

  useEffect(() => {
    if (!authReady || !period || !teams) return;
    const selectedSchema = teams.find((team) => team.id === teamId)?.schema;
    if (!selectedSchema) return;
    const key = plannerKey(cacheOwner, teamId, period);
    const controller = new AbortController();
    setLoadingCalendar(true);
    setLoadedDraftKey("");
    setFairnessNotes([]);
    const timer = setTimeout(() => {
      void (async () => {
        setLoadingCalendar(true);
        setCalendarError("");
        try {
          const query = new URLSearchParams(
            Object.entries(period).map(([key, value]) => [key, String(value)]),
          );
          const response = await authFetch(`/api/calendar?${query}`, {
            cache: "no-store",
            signal: controller.signal,
          });
          if (!response.ok) throw await responseError(response, "بازه‌ی انتخاب‌شده معتبر نیست.");
          const nextCalendar = (await response.json()) as Calendar;
          if (controller.signal.aborted) return;
          setCalendar(nextCalendar);
          setHolidays(nextCalendar.holidays);
          const draftResponse = await authFetch(`/api/teams/${teamId}/draft?${query}`, { cache: "no-store", signal: controller.signal });
          if (!draftResponse.ok) throw await responseError(draftResponse, "دریافت برنامه ذخیره‌شده انجام نشد.");
          const draft = await draftResponse.json() as { exists: boolean; assignments: Assignments; notes?: string[]; updated_at: string | null; monitoring_options?: MonitoringOptions; availability_version?: number };
          if (controller.signal.aborted) return;
          const savedAssignments = Object.fromEntries(selectedSchema.assignment_roles.map((role) => {
            const values = draft.assignments[role.id];
            return [role.id, Array.isArray(values) && values.length === nextCalendar.days.length ? values : Array(nextCalendar.days.length).fill("")];
          }));
          const version = acceptAvailabilityVersion(draft.availability_version ?? 0);
          const restored = cacheOwner && (profile.isAdmin || profile.adminTeams.includes(teamId))
            ? readWorkingPlan(key, draft.updated_at, selectedSchema.assignment_roles.map((role) => role.id), nextCalendar.days.length, nextCalendar.holidays, version)
            : null;
          const normalize = (name: string) => normalizePersonName(name, data?.name_aliases);
          setAssignments(Object.fromEntries(Object.entries(restored?.assignments ?? savedAssignments).map(([role, names]) => [role, names.map(normalize)])));
          setMonitoringOptions(readMonitoringOptions(restored?.monitoringOptions ?? draft.monitoring_options, normalize));
          setDraftSavedAt(draft.updated_at);
          setDraftDirty(Boolean(restored));
          setFairnessNotes(restored?.notes ?? (version === (draft.availability_version ?? 0) ? draft.notes ?? [] : []));
          setLoadedDraftKey(key);
        } catch (error) {
          if (!controller.signal.aborted) setCalendarError(errorMessage(error));
        } finally {
          if (!controller.signal.aborted) setLoadingCalendar(false);
        }
      })();
    }, 180);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [period, teams, teamId, authFetch, authReady, cacheOwner, profile.isAdmin, profile.adminTeams, data?.name_aliases]);

  useEffect(() => {
    if (!cacheOwner || !workingKey || loadedDraftKey !== workingKey || loadingCalendar || !canManageTeam || !draftDirty) return;
    writeWorkingPlan(workingKey, { assignments, notes: fairnessNotes, holidays, baseSavedAt: draftSavedAt, monitoringOptions, availabilityVersion });
  }, [assignments, cacheOwner, canManageTeam, draftDirty, draftSavedAt, fairnessNotes, holidays, loadedDraftKey, loadingCalendar, workingKey, monitoringOptions, availabilityVersion]);

  useEffect(() => {
    if (cacheOwner && period && data && fileState === "ready") writePlannerSelection(cacheOwner, teamId, period, data.defaults);
  }, [cacheOwner, period, teamId, data, fileState]);

  useEffect(() => () => {
    if (toastTimer.current) clearTimeout(toastTimer.current);
  }, []);

  useEffect(() => {
    const fitVisibleTooltips = () => {
      document.querySelectorAll<HTMLElement>(".assignment-day-marker:hover, .availability-day-marker:hover, .holiday-days button:focus-visible")
        .forEach(fitCalendarTooltips);
    };
    window.addEventListener("resize", fitVisibleTooltips);
    return () => window.removeEventListener("resize", fitVisibleTooltips);
  }, []);

  useEffect(() => {
    if (!calendarMenu) return;
    const closeMenu = () => setCalendarMenu(null);
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeMenu();
    };
    document.addEventListener("click", closeMenu);
    document.addEventListener("scroll", closeMenu, true);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("click", closeMenu);
      document.removeEventListener("scroll", closeMenu, true);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [calendarMenu]);

  const selectedCount = useMemo(() => {
    if (!calendar) return 0;
    const count = calendar.days.length;
    return assignmentRoles.reduce((total, role) => {
      const allowed = new Set((data?.users[role.id] ?? []).map((person) => person.value));
      return total + (assignments[role.id] ?? []).slice(0, count).filter((name) => allowed.has(name)).length;
    }, 0);
  }, [assignmentRoles, assignments, calendar, data?.users]);
  const complete = Boolean(calendar && assignmentRoles.length && selectedCount === calendar.days.length * assignmentRoles.length);

  const ready = Boolean(
    calendar
    && calendar.days.length > 0
    && selectedCount === calendar.days.length * assignmentRoles.length
    && !calendarError
    && loadedDraftKey === workingKey
    && !loadingCalendar
    && !suggesting
    && !exporting,
  );

  const uploadReady = Boolean(
    canManageTeam
    && planningMode === "excel"
    && period
    && calendar
    && uploadedWorkbook
    && !calendar.submission_closed
    && !calendarError
    && !loadingCalendar
    && !uploadSubmitting,
  );

  const ownNames = useMemo(() => ownMemberNames(members, profile.email, name => normalizePersonName(name, data?.name_aliases)), [members, profile.email, data?.name_aliases]);
  const personalDays = useMemo(() => loadedDraftKey === workingKey && !loadingCalendar
    ? ownOncallDays(assignments, ownNames, name => normalizePersonName(name, data?.name_aliases))
    : new Set<number>(), [assignments, ownNames, loadedDraftKey, workingKey, loadingCalendar, data?.name_aliases]);

  const availabilityPeople = useMemo(() => {
    if (!data) return [];
    const seen = new Set<string>();
    return (Object.values(data.users).flat() as Person[]).filter((person) => {
      if (seen.has(person.value)) return false;
      seen.add(person.value);
      return canManageTeam || ownNames.has(normalizePersonName(person.value, data.name_aliases));
    });
  }, [canManageTeam, data, ownNames]);

  const activeAvailabilityNotes = useMemo(() => {
    if (!calendar) return [];
    const dates = new Set(calendar.days.map((day) => day.jalali));
    return availabilityNotes.filter((note) => (note.kind ?? "unavailable") === "unavailable" && !note.deleted_at && !note.is_expired && dates.has(note.date));
  }, [availabilityNotes, calendar]);
  const activePreferredNotes = useMemo(() => {
    const dates = new Set(calendar?.days.map(day => day.jalali) ?? []);
    return availabilityNotes.filter(note => note.kind === "preferred" && !note.deleted_at && !note.is_expired && dates.has(note.date));
  }, [availabilityNotes, calendar]);

  useEffect(() => {
    if (!availabilityPeople.length) return;
    setAvailabilityDraft((current) => availabilityPeople.some((person) => person.value === current.memberName)
      ? current
      : { ...current, memberName: availabilityPeople[0].value });
  }, [availabilityPeople]);

  function updatePeriod(field: keyof Period, value: number) {
    if (field === "year" || field === "month") countTouched.current = false;
    setPeriod((current) => {
      if (!current) return current;
      const next = { ...current, [field]: value };
      if ((field === "year" || field === "month") && !countTouched.current) {
        next.count = value && field === "month" ? (value <= 6 ? 31 : value <= 11 ? 30 : 29) : current.count;
      }
      return next;
    });
  }

  function updateAssignment(role: Role, index: number, value: string) {
    if (!canManageTeam || loadingCalendar || loadedDraftKey !== workingKey) return;
    if (isMonitoring && calendar) {
      const problem = monitoringChoiceError(assignments, assignmentRoles, calendar.days, availabilityNotes, role, index, value);
      if (problem) { showToast(problem); return; }
    }
    setAssignments((current) => {
      const next = [...current[role]];
      next[index] = value;
      return { ...current, [role]: next };
    });
    setFairnessNotes([]);
    setDraftDirty(true);
  }

  function openDayAssignment(day: CalendarDay, index: number) {
    if (day.is_past || !canManageTeam || planningMode !== "planner" || loadingCalendar || suggesting || exporting || !data) return;
    setCalendarMenu(null);
    setDayAssignment({
      day,
      values: Object.fromEntries(assignmentRoles.map((role) => [
        role.id,
        (data.users[role.id] ?? []).some((person) => person.value === assignments[role.id]?.[index]) ? assignments[role.id][index] : "",
      ])),
    });
  }

  function saveDayAssignment() {
    if (!dayAssignment || !canManageTeam || !calendar || !data || loadingCalendar || suggesting) return;
    const index = calendar.days.findIndex((day) => day.jalali === dayAssignment.day.jalali);
    if (index < 0 || calendar.days[index].is_past) { setDayAssignment(null); return; }
    const values = Object.fromEntries(assignmentRoles.map((role) => {
      const value = dayAssignment.values[role.id] ?? "";
      return [role.id, (data.users[role.id] ?? []).some((person) => person.value === value) ? value : ""];
    }));
    if (assignmentRoles.every((role) => assignments[role.id]?.[index] === values[role.id])) { setDayAssignment(null); return; }
    if (isMonitoring) {
      const next = Object.fromEntries(assignmentRoles.map(role => [role.id, (assignments[role.id] ?? []).map((name, day) => day === index ? values[role.id] : name)]));
      for (const role of assignmentRoles) {
        const problem = monitoringChoiceError(next, assignmentRoles, calendar.days, availabilityNotes, role.id, index, values[role.id]);
        if (problem) { showToast(problem); return; }
      }
    }
    setAssignments((current) => {
      const next = { ...current };
      for (const role of assignmentRoles) {
        next[role.id] = [...(current[role.id] ?? [])];
        next[role.id][index] = values[role.id];
      }
      return next;
    });
    setFairnessNotes([]);
    setDraftDirty(true);
    setDayAssignment(null);
    showToast("مسئول این روز در برنامه ثبت شد.");
  }

  async function autoFill() {
    if (!period || !calendar || !data || !canManageTeam || loadingCalendar || exporting || suggesting || loadedDraftKey !== workingKey) return;
    const key = workingKey;
    setSuggesting(true);
    try {
      const response = await authFetch("/api/schedules/suggest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...planningPayload(period, teamId, holidays, data.users), ...(isMonitoring ? { monitoring_options: monitoringOptions } : {}) }),
      });
      if (!response.ok) throw await responseError(response, "محاسبه‌ی برنامه انجام نشد.");
      const suggestion = (await response.json()) as Suggestion;
      if (activeWorkingKey.current !== key) return;
      setAssignments(suggestion.assignments);
      const version = acceptAvailabilityVersion(suggestion.availability_version ?? 0);
      setFairnessNotes(version === (suggestion.availability_version ?? 0) ? suggestion.notes : []);
      setDraftDirty(true);
      showToast("برنامه با توجه به سابقه و تعطیلات دوباره محاسبه شد.");
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setSuggesting(false);
    }
  }

  function applySavedDraft(result: SavedDraft, key: string, submitted: PlanSnapshot, replacePlan = false) {
    acknowledgeWorkingPlan(key, result.updated_at, submitted);
    if (activeWorkingKey.current !== key) return;
    setDraftSavedAt(result.updated_at);
    if (JSON.stringify(currentPlan.current) !== JSON.stringify(submitted)) return;
    const version = acceptAvailabilityVersion(result.availability_version ?? 0);
    if (replacePlan && result.assignments) {
      setAssignments(Object.fromEntries(assignmentRoles.map(role => [role.id,
        (result.assignments?.[role.id] ?? []).map(name => (data?.users[role.id] ?? []).some(person => person.value === name) ? name : ""),
      ])));
      setMonitoringOptions(readMonitoringOptions(result.monitoring_options, name => normalizePersonName(name, data?.name_aliases)));
    }
    removeWorkingPlan(key);
    setDraftDirty(false);
    setFairnessNotes(version === (result.availability_version ?? 0) ? result.notes ?? [] : []);
  }

  async function saveDraft() {
    if (!period || !calendar || !data || !canManageTeam || draftSaving || requestSubmitting || uploadSubmitting || loadingCalendar || loadedDraftKey !== workingKey) return;
    setDraftSaving(true);
    const key = workingKey;
    const submitted = {
      assignments: Object.fromEntries(assignmentRoles.map((role) => [role.id, (assignments[role.id] ?? []).slice(0, period.count)])),
      notes: complete ? fairnessNotes : [],
      monitoring_options: monitoringOptions,
      availability_version: availabilityVersion,
    };
    try {
      const response = await authFetch(`/api/teams/${teamId}/draft`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...period,
          ...submitted,
          holidays,
        }),
      });
      if (!response.ok) throw await responseError(response, "ذخیره برنامه انجام نشد.");
      const result = await response.json() as SavedDraft;
      applySavedDraft(result, key, submitted);
      showToast("برنامه این ماه ذخیره شد.");
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setDraftSaving(false);
    }
  }

  async function setGlobalHoliday(day: CalendarDay, isHoliday: boolean) {
    if (day.is_past || !profile.isAdmin || updatingHoliday) return;
    setUpdatingHoliday(true);
    try {
      const response = await authFetch("/api/calendar", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ date: day.jalali, is_holiday: isHoliday }),
      });
      if (!response.ok) throw await responseError(response, "تغییر وضعیت روز انجام نشد.");
      const updatedDay = (await response.json()) as CalendarDay;
      setCalendar((current) => current ? {
        ...current,
        days: current.days.map((item) => item.jalali === updatedDay.jalali ? updatedDay : item),
        holidays: isHoliday
          ? Array.from(new Set([...current.holidays, updatedDay.jalali]))
          : current.holidays.filter((date) => date !== updatedDay.jalali),
      } : current);
      setHolidays((current) => isHoliday
        ? Array.from(new Set([...current, updatedDay.jalali]))
        : current.filter((date) => date !== updatedDay.jalali));
      setCalendarMenu(null);
      setFairnessNotes([]);
      setDraftDirty(true);
      showToast(isHoliday ? "این روز برای همه تعطیل شد." : "این روز برای همه عادی شد.");
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setUpdatingHoliday(false);
    }
  }

  async function loadHistory(id = teamId, background = false) {
    const requestId = ++historyRequest.current;
    if (!background) {
      setSidebarOpen(true); setSidebarTab("history"); setHistoryOpen(true); setRequestsOpen(false); setHistoryLoading(true);
    }
    try {
      const query = new URLSearchParams({ limit: "100", team_id: id });
      const response = await authFetch(`/api/final-exports?${query.toString()}`, { cache: "no-store", signal: AbortSignal.timeout(15_000) });
      if (!response.ok) throw await responseError(response, "دریافت تاریخچه انجام نشد.");
      const result = (await response.json()) as { items: HistoryItem[] };
      if (requestId !== historyRequest.current) return;
      setHistoryItems(result.items);
    } catch (error) {
      if (background) throw error;
      if (requestId === historyRequest.current) showToast(errorMessage(error));
    } finally {
      if (requestId === historyRequest.current) setHistoryLoading(false);
    }
  }

  async function loadRequests(id = teamId, background = false) {
    const requestId = ++requestsRequest.current;
    if (!background) {
      setSidebarOpen(true); setSidebarTab("requests"); setHistoryOpen(false); setRequestsOpen(true); setRequestsLoading(true);
    }
    try {
      const query = new URLSearchParams({ team_id: id });
      const response = await authFetch(`/api/requests?${query.toString()}`, { cache: "no-store", signal: AbortSignal.timeout(15_000) });
      if (!response.ok) throw await responseError(response, "دریافت درخواست‌ها انجام نشد.");
      const result = (await response.json()) as { items: RequestItem[] };
      if (requestId !== requestsRequest.current) return;
      setRequestItems(current => JSON.stringify(current) === JSON.stringify(result.items) ? current : result.items);
    } catch (error) {
      if (background) throw error;
      if (requestId === requestsRequest.current) showToast(errorMessage(error));
    } finally {
      if (requestId === requestsRequest.current) setRequestsLoading(false);
    }
  }

  useDataRefresh(["history"], () => loadHistory(teamId, true), authReady && sidebarOpen && sidebarTab === "history");
  useDataRefresh(["requests", "clock"], async () => {
    await loadRequests(teamId, true);
    if (requestFlowId !== null) await loadRequestFlow(requestFlowId, true);
  }, authReady && sidebarOpen && sidebarTab === "requests");
  useDataRefresh(["availability", "clock", "members"], () => loadAvailabilityNotes(teamId, undefined, true), authReady);
  useDataRefresh(["members"], () => loadMembersFromDb(teamId, true), authReady);
  useDataRefresh(["calendar", "clock"], refreshCalendar, authReady);
  useDataRefresh(["draft", "members"], refreshDraft, authReady);

  useEffect(() => {
    const pastDates = new Set(calendar?.days.filter(day => day.is_past).map(day => day.jalali));
    setCalendarMenu(current => current && pastDates.has(current.day.jalali) ? null : current);
    setDayAssignment(current => current && pastDates.has(current.day.jalali) ? null : current);
  }, [calendar]);

  async function refreshCalendar() {
    if (!period || !calendar || loadingCalendar) return false;
    const key = workingKey;
    const query = new URLSearchParams(Object.entries(period).map(([key, value]) => [key, String(value)]));
    const response = await authFetch(`/api/calendar?${query}`, { cache: "no-store", signal: AbortSignal.timeout(15_000) });
    if (!response.ok) throw await responseError(response, "دریافت تقویم انجام نشد.");
    const next = await response.json() as Calendar;
    if (activeWorkingKey.current !== key) return;
    if (JSON.stringify(holidays) !== JSON.stringify(next.holidays)) setFairnessNotes([]);
    setCalendar(current => JSON.stringify(current) === JSON.stringify(next) ? current : next);
    setHolidays(current => JSON.stringify(current) === JSON.stringify(next.holidays) ? current : next.holidays);
  }

  async function refreshDraft() {
    if (!period || !schema || loadingCalendar || loadedDraftKey !== workingKey || draftDirty || draftSaving || dayAssignment || membersOpen) return false;
    const key = workingKey;
    const query = new URLSearchParams(Object.entries(period).map(([key, value]) => [key, String(value)]));
    const response = await authFetch(`/api/teams/${teamId}/draft?${query}`, { cache: "no-store", signal: AbortSignal.timeout(15_000) });
    if (!response.ok) throw await responseError(response, "دریافت برنامه ذخیره‌شده انجام نشد.");
    const draft = await response.json() as { assignments: Assignments; notes?: string[]; updated_at: string | null; monitoring_options?: MonitoringOptions; availability_version?: number };
    if (activeWorkingKey.current !== key) return;
    const view = currentUi.current;
    if (view.draftDirty || view.draftSaving || view.dayAssignment || view.membersOpen || view.loadingCalendar) return false;
    setAssignments(current => JSON.stringify(current) === JSON.stringify(draft.assignments) ? current : draft.assignments);
    setDraftSavedAt(draft.updated_at);
    setMonitoringOptions(readMonitoringOptions(draft.monitoring_options, name => normalizePersonName(name, data?.name_aliases)));
    const version = acceptAvailabilityVersion(draft.availability_version ?? 0);
    setFairnessNotes(version === (draft.availability_version ?? 0) ? draft.notes ?? [] : []);
  }

  async function loadAvailabilityNotes(id = teamId, selectedDate?: Pick<AvailabilityDraft, "year" | "month" | "day">, background = false) {
    if (!id) return;
    if (background && currentUi.current.teamId !== id) return;
    const requestId = (availabilityRequest.current[id] ?? 0) + 1;
    availabilityRequest.current[id] = requestId;
    if (!background) setAvailabilityLoading(true);
    try {
      const query = new URLSearchParams({ team_id: id, kind: "all" });
      const response = await authFetch(`/api/availability-notes?${query}`, { cache: "no-store", signal: AbortSignal.timeout(15_000) });
      if (!response.ok) throw await responseError(response, "دریافت اطلاعات درخواست عدم آنکالي انجام نشد.");
      const result = await response.json() as {
        items: AvailabilityNote[];
        limit_per_kind?: number;
        today?: { year: number; month: number; day: number };
        availability_version?: number;
      };
      if (requestId !== availabilityRequest.current[id] || currentUi.current.teamId !== id) return;
      setAvailabilityNotes(result.items);
      setDayRequestLimit(result.limit_per_kind ?? 4);
      if ((result.availability_version ?? 0) > availabilityContext.current.version) setFairnessNotes([]);
      acceptAvailabilityVersion(result.availability_version ?? 0);
      if (result.today && !background) {
        setAvailabilityDraft((current) => ({
          ...current,
          ...(selectedDate ?? result.today),
          memberName: availabilityPeople.some((person) => person.value === current.memberName)
            ? current.memberName
            : availabilityPeople[0]?.value ?? "",
        }));
      }
    } catch (error) {
      if (background) throw error;
      if (requestId === availabilityRequest.current[id] && currentUi.current.teamId === id) showToast(errorMessage(error));
    } finally {
      if (requestId === availabilityRequest.current[id] && currentUi.current.teamId === id) setAvailabilityLoading(false);
    }
  }

  function openAvailability(kind: AvailabilityKind = "unavailable") {
    setSidebarOpen(true);
    setSidebarTab(kind === "preferred" ? "preferred" : "availability");
    setHistoryOpen(false);
    setRequestsOpen(false);
    setAvailabilityFormOpen(false);
    void loadAvailabilityNotes(teamId);
  }

  function changeTeam(value: string) {
    historyRequest.current++;
    requestsRequest.current++;
    setHistoryLoading(false);
    setRequestsLoading(false);
    const canManageSelected = profile.isAdmin || profile.adminTeams.includes(value);
    const selectedSchema = data?.teams.find((team) => team.id === value)?.schema;
    setTeamId(value);
    if (selectedSchema) {
      setMembers(Object.fromEntries(selectedSchema.member_groups.map((group) => [group.id, []])));
      setMemberRole(selectedSchema.member_groups[0]?.id ?? "");
      setAssignments(emptyAssignments(selectedSchema.assignment_roles, calendar?.days.length ?? period?.count ?? 0));
    }
    setDraftDirty(false);
    setDraftSavedAt(null);
    if (!canManageSelected) setPlanningMode("planner");
    setUploadedWorkbook(null);
    if (uploadInput.current) uploadInput.current.value = "";
    setMembersOpen(false);
    void loadMembersFromDb(value);
    void loadAvailabilityNotes(value);
    if (sidebarOpen && !canManageSelected && sidebarTab !== "availability" && sidebarTab !== "preferred") setSidebarOpen(false);
    if (sidebarOpen && sidebarTab === "history") void loadHistory(value);
    if (sidebarOpen && sidebarTab === "requests") void loadRequests(value);
  }

  function choosePlanningMode(mode: PlanningMode) {
    if (!canManageTeam || mode === planningMode) return;
    setPlanningMode(mode);
    if (mode === "planner") {
      setUploadedWorkbook(null);
      if (uploadInput.current) uploadInput.current.value = "";
    }
  }

  function chooseWorkbook(file: File | null) {
    setUploadDragging(false);
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".xlsx")) {
      setUploadedWorkbook(null);
      if (uploadInput.current) uploadInput.current.value = "";
      showToast("فقط فایل Excel با پسوند xlsx قابل بارگذاری است.");
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      setUploadedWorkbook(null);
      if (uploadInput.current) uploadInput.current.value = "";
      showToast("حجم فایل اکسل باید کمتر از ۱۰ مگابایت باشد.");
      return;
    }
    setUploadedWorkbook(file);
  }

  async function downloadTeamTemplate() {
    if (!period || !calendar || templateDownloading) return;
    setTemplateDownloading(true);
    try {
      const query = new URLSearchParams(Object.entries(period).map(([key, value]) => [key, String(value)]));
      const response = await authFetch(`/api/teams/${teamId}/template?${query}`, { cache: "no-store" });
      if (!response.ok) throw await responseError(response, "دریافت قالب تیم انجام نشد.");
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      const teamName = data?.teams.find((team) => team.id === teamId)?.name ?? teamId;
      anchor.href = url;
      anchor.download = `قالب ${teamName} - ${calendar.title}.xlsx`;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 0);
      showToast("قالب اختصاصی تیم دانلود شد.");
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setTemplateDownloading(false);
    }
  }

  async function submitUploadedRequest() {
    if (!period || !uploadedWorkbook || !uploadReady || draftSaving || requestSubmitting) return;
    const key = workingKey, submitted = currentPlan.current, submittedFile = uploadedWorkbook;
    setUploadSubmitting(true);
    try {
      const form = new FormData();
      form.append("team_id", teamId);
      for (const [key, value] of Object.entries(period)) form.append(key, String(value));
      form.append("workbook", uploadedWorkbook);
      if (isMonitoring) form.append("monitoring_options", JSON.stringify(monitoringOptions));
      const response = await authFetch("/api/requests/upload", { method: "POST", body: form });
      if (!response.ok) throw await responseError(response, "ارسال فایل اکسل انجام نشد.");
      const result = await response.json() as { draft?: SavedDraft };
      if (result.draft) applySavedDraft(result.draft, key, submitted, true);
      setUploadedWorkbook(current => current === submittedFile ? null : current);
      if (uploadInput.current?.files?.[0] === submittedFile) uploadInput.current.value = "";
      showToast(result.draft ? "درخواست ارسال و برنامه این ماه ذخیره شد." : "درخواست برای بررسی ارسال شد.");
      if (activeWorkingKey.current === key) await loadRequests();
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setUploadSubmitting(false);
    }
  }

  function reserveFromCalendar(day: CalendarDay, kind: AvailabilityKind = "unavailable") {
    if (day.is_past) return;
    const [year, month, date] = day.jalali.split("/").map(Number);
    const selectedDate = { year, month, day: date };
    setCalendarMenu(null);
    setSidebarOpen(true);
    setSidebarTab(kind === "preferred" ? "preferred" : "availability");
    setHistoryOpen(false);
    setRequestsOpen(false);
    setAvailabilityFormOpen(true);
    setAvailabilityDraft((current) => ({
      ...current,
      ...selectedDate,
      memberName: availabilityPeople.some((person) => person.value === current.memberName)
        ? current.memberName
        : availabilityPeople[0]?.value || "",
    }));
    void loadAvailabilityNotes(teamId, selectedDate);
  }

  async function submitAvailability() {
    if (!availabilityDraft.memberName || (availabilityKind === "unavailable" && !availabilityDraft.description.trim()) || availabilitySubmitting || availabilityLimitReached) return;
    const submitted = availabilityDraft, kind = availabilityKind, tab = sidebarTab;
    setAvailabilitySubmitting(true);
    try {
      const response = await authFetch("/api/availability-notes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          team_id: teamId,
          member_name: availabilityDraft.memberName,
          year: availabilityDraft.year,
          month: availabilityDraft.month,
          day: availabilityDraft.day,
          description: availabilityDraft.description.trim(),
          shift: isMonitoring ? availabilityDraft.shift : "all",
          kind,
        }),
      });
      if (!response.ok) throw await responseError(response, "ثبت اطلاعات درخواست عدم آنکالي انجام نشد.");
      const note = await response.json() as AvailabilityNote;
      acceptAvailabilityVersion(note.availability_version ?? 0);
      setFairnessNotes([]);
      setAvailabilityNotes((current) => [...current.filter(item => item.id !== note.id), note].sort((a, b) => a.date.localeCompare(b.date)));
      setAvailabilityDraft(current => current === submitted ? { ...current, description: "" } : current);
      if (currentUi.current.sidebarTab === tab) setAvailabilityFormOpen(false);
      showToast(kind === "preferred" ? (canManageTeam ? "درخواست آنکالی ثبت شد؛ برای اعمال، تکمیل خودکار را اجرا کنید." : "درخواست آنکالی ثبت شد؛ مدیر تیم آن را در برنامه بررسی می‌کند.") : "اطلاعات درخواست عدم آنکالي ثبت شد.");
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setAvailabilitySubmitting(false);
    }
  }

  async function deleteAvailability(id: number) {
    try {
      const response = await authFetch(`/api/availability-notes/${id}`, { method: "DELETE" });
      if (!response.ok) throw await responseError(response, "حذف اطلاعات درخواست عدم آنکالي انجام نشد.");
      setAvailabilityNotes((current) => current.filter((note) => note.id !== id));
      setFairnessNotes([]);
      showToast("درخواست روز حذف شد.");
    } catch (error) {
      showToast(errorMessage(error));
    }
  }

  function sidebarTabs(active: SidebarTab) {
    return <div className="sidebar-tabs">
      <button className={active === "history" ? "active" : ""} type="button" onClick={() => active !== "history" && void loadHistory()}>تاریخچه</button>
      <button className={active === "requests" ? "active" : ""} type="button" onClick={() => active !== "requests" && void loadRequests()}>درخواست‌ها</button>
      <button className={active === "availability" ? "active" : ""} type="button" onClick={() => active !== "availability" && openAvailability()}>عدم آنکالی</button>
      <button className={active === "preferred" ? "active" : ""} type="button" onClick={() => active !== "preferred" && openAvailability("preferred")}>درخواست آنکالی</button>
    </div>;
  }

  function requestBody() {
    if (!period || !data) return null;
    return {
      team_id: teamId,
      ...period,
      holidays,
      users: Object.fromEntries(assignmentRoles.map((role) => [role.id, (data.users[role.id] ?? []).map((person) => person.value)])),
      assignments: Object.fromEntries(assignmentRoles.map((role) => [role.id, (assignments[role.id] ?? []).slice(0, period.count)])),
      notes: fairnessNotes,
      availability_version: availabilityVersion,
      ...(isMonitoring ? { monitoring_options: monitoringOptions } : {}),
    };
  }

  async function submitRequest() {
    const body = requestBody();
    if (!body || !ready || calendar?.submission_closed || requestSubmitting || draftSaving) return;
    const key = workingKey, submitted = currentPlan.current;
    setRequestSubmitting(true);
    try {
      const response = await authFetch("/api/requests", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!response.ok) throw await responseError(response, "ارسال درخواست انجام نشد.");
      const result = await response.json() as { draft?: SavedDraft };
      if (result.draft) applySavedDraft(result.draft, key, submitted);
      showToast(result.draft ? "درخواست ارسال و برنامه این ماه ذخیره شد." : "درخواست برای بررسی ارسال شد.");
      if (activeWorkingKey.current === key) await loadRequests();
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setRequestSubmitting(false);
    }
  }

  async function reviewRequest(id: number, status: "approved" | "rejected") {
    if (status === "rejected") {
      setRejection({ id, reason: "" });
      return;
    }
    setApprovalId(id);
  }

  async function submitApprovalRequest() {
    if (approvalId === null || approvalSubmitting) return;
    setApprovalSubmitting(true);
    try {
      const response = await authFetch(`/api/requests/${approvalId}/review`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "approved", explanation: "" }) });
      if (!response.ok) throw await responseError(response, "بررسی درخواست انجام نشد.");
      setApprovalId(null);
      await loadRequests();
      showToast("درخواست تأیید شد.");
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setApprovalSubmitting(false);
    }
  }

  async function toggleRequestFlow(id: number) {
    if (requestFlowId === id) { setRequestFlowId(null); return; }
    setRequestFlowId(id);
    await loadRequestFlow(id);
  }

  async function loadRequestFlow(id: number, background = false) {
    const requestId = ++requestFlowRequest.current;
    if (!background) setRequestFlowLoading(id);
    try {
      const response = await authFetch(`/api/requests/${id}/events`, { cache: "no-store", signal: AbortSignal.timeout(15_000) });
      if (!response.ok) throw await responseError(response, "دریافت روند درخواست انجام نشد.");
      const result = await response.json() as { request: { events?: RequestEvent[] } };
      if (requestId === requestFlowRequest.current) setRequestFlow((current) => ({ ...current, [id]: result.request.events ?? [] }));
    } catch (error) { if (background) throw error; showToast(errorMessage(error)); }
    finally { if (requestId === requestFlowRequest.current) setRequestFlowLoading(null); }
  }

  async function submitRejection() {
    if (!rejection?.reason.trim() || rejectionSubmitting) return;
    setRejectionSubmitting(true);
    try {
      const response = await authFetch(`/api/requests/${rejection.id}/review`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "rejected", explanation: rejection.reason.trim() }) });
      if (!response.ok) throw await responseError(response, "بررسی درخواست انجام نشد.");
      setRejection(null);
      await loadRequests();
      showToast("درخواست رد شد.");
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setRejectionSubmitting(false);
    }
  }

  async function deleteRequest(id: number) {
    try {
      const response = await authFetch(`/api/requests/${id}`, { method: "DELETE" });
      if (!response.ok) throw await responseError(response, "حذف درخواست انجام نشد.");
      setRequestItems((items) => items.map((item) => item.id === id ? { ...item, status: "deleted" } : item));
      showToast("درخواست حذف شد.");
    } catch (error) {
      showToast(errorMessage(error));
    }
  }

  async function downloadAuthenticatedFile(path: string, filename: string, fallback: string) {
    try {
      const response = await authFetch(path, { cache: "no-store" });
      if (!response.ok) throw await responseError(response, fallback);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (error) {
      showToast(errorMessage(error));
    }
  }

  async function downloadRequest(id: number, filename = "درخواست آنکال.xlsx") {
    await downloadAuthenticatedFile(`/api/requests/${id}/export`, filename, "دانلود فایل درخواست انجام نشد.");
  }

  function updateMember(id: string, field: "firstName" | "lastName" | "countryCode" | "phone" | "email", value: string) {
    setMembers((current) => ({
      ...current,
      [memberRole]: (current[memberRole] ?? []).map((member) => member.id === id ? { ...member, [field]: value } : member),
    }));
  }

  function addMember() {
    setMembers((current) => ({
      ...current,
      [memberRole]: [...(current[memberRole] ?? []), { id: crypto.randomUUID(), firstName: "", lastName: "", countryCode: "+98", phone: "", email: "", isAdmin: memberRole === "planners" }],
    }));
  }

  function toggleMemberAdmin(id: string) {
    if (memberRole === "planners") return;
    setMembers((current) => ({
      ...current,
      [memberRole]: (current[memberRole] ?? []).map((member) => member.id === id ? { ...member, isAdmin: !member.isAdmin } : member),
    }));
  }

  function removeMember(id: string) {
    setMembers((current) => ({ ...current, [memberRole]: (current[memberRole] ?? []).filter((member) => member.id !== id) }));
  }

  function memberUsers(value: Record<Role, Member[]>, selectedSchema = schema) {
    return selectedSchema ? assignmentUsers(selectedSchema, value) : {};
  }

  async function loadMembersFromDb(id: string, background = false) {
    if (background && (currentUi.current.membersOpen || !data)) return false;
    const requestId = ++membersRequest.current;
    try {
      const response = await authFetch(`/api/teams/${id}/members`, { cache: "no-store", signal: AbortSignal.timeout(15_000) });
      if (!response.ok) throw await responseError(response, "دریافت اعضای تیم انجام نشد.");
      const result = (await response.json()) as { members: Record<Role, Member[]>; schema: TeamSchema };
      if (requestId !== membersRequest.current || currentUi.current.teamId !== id) return;
      if (background && currentUi.current.membersOpen) return false;
      for (const group of result.schema.member_groups) {
        result.members[group.id] ??= [];
        result.members[group.id] = result.members[group.id].map((member) => ({ ...member, countryCode: member.countryCode || "+98", email: member.email || "", isAdmin: Boolean(member.isAdmin) }));
      }
      const users = memberUsers(result.members, result.schema);
      setMembers(result.members);
      setMemberRole((current) => result.schema.member_groups.some((group) => group.id === current) ? current : result.schema.member_groups[0]?.id ?? "");
      setData((current) => current ? { ...current, users } : current);
    } catch (error) { if (background) throw error; }
  }

  async function saveMembers() {
    if (!data) return;
    if (!schema || schema.member_groups.some((group) => group.participates !== false && !(members[group.id] ?? []).some((member) => memberName(member)))) {
      showToast("هر فهرست باید حداقل یک عضو داشته باشد.");
      return;
    }
    if ((members.planners ?? []).some(member => memberName(member) && !member.email.trim())) {
      showToast("برای برنامه‌ریز باید ایمیل حساب سامانه ثبت شود.");
      return;
    }
    const body = Object.fromEntries(schema.member_groups.map((group) => [group.id, (members[group.id] ?? []).filter((member) => memberName(member)).map((member) => ({ first_name: member.firstName, last_name: member.lastName, country_code: member.countryCode || "+98", phone: member.phone, email: member.email, is_admin: member.isAdmin }))]));
    const response = await authFetch(`/api/teams/${teamId}/members`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!response.ok) { showToast(errorMessage(await responseError(response, "ذخیره اعضا انجام نشد."))); return; }
    const saved = await response.json() as { members: Record<string, Member[]> };
    const users = memberUsers(saved.members);
    setMembers(saved.members);
    setData((current) => current ? { ...current, users } : current);
    setAssignments((current) => Object.fromEntries(assignmentRoles.map((role) => {
      const allowed = new Set((users[role.id] ?? []).map((person) => person.value));
      return [role.id, (current[role.id] ?? Array(calendar?.days.length ?? 0).fill("")).map(name => normalizePersonName(name, data.name_aliases)).map(name => allowed.has(name) ? name : "")];
    })));
    setDraftDirty(true);
    setFairnessNotes([]);
    setMembersOpen(false);
    showToast("فهرست اعضای تیم ذخیره شد.");
  }

  async function exportWorkbook() {
    if (!period || !calendar || !ready || !data) return;
    setExporting(true);
    try {
      const schedule = {
        team_id: teamId,
        ...period,
        assignments: Object.fromEntries(assignmentRoles.map((role) => [role.id, (assignments[role.id] ?? []).slice(0, period.count)])),
        users: Object.fromEntries(assignmentRoles.map((role) => [role.id, (data.users[role.id] ?? []).map((person) => person.value)])),
        ...(isMonitoring ? { monitoring_options: monitoringOptions } : {}),
      };
      const form = new FormData();
      form.append("schedule", JSON.stringify(schedule));
      const response = await authFetch("/api/export", { method: "POST", body: form });
      if (!response.ok) throw await responseError(response, "ساخت فایل اکسل انجام نشد.");
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      const teamName = data.teams.find((team) => team.id === teamId)?.name ?? teamId;
      anchor.download = periodFilename(calendar, "xlsx", teamName);
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 0);
      showToast("فایل اکسل با موفقیت ساخته شد.");
    } catch (error) {
      showToast(errorMessage(error));
    } finally {
      setExporting(false);
    }
  }

  return (
    <>
      <a className="skip-link" href="#main-content">رفتن به محتوای اصلی</a>
      <header className="page-header">
        <HoverLogo />
        <div className="header-content">
          <Link className="header-home-link" href="/" aria-label="بازگشت به صفحه اصلی">
            <p className="eyebrow">ON-CALL PLANNER</p>
            <h1>برنامه‌ریز آنکال</h1>
          </Link>
          <p className="header-copy">{canManageTeam ? `روزها را تنظیم کنید، ${isMonitoring ? "شیفت‌های صبح و شب" : hasSecondLayer ? "مسئول L1 و L2" : "مسئول تیم"} را انتخاب کنید و فایل آماده را تحویل بگیرید.` : "نمای تیم، تاریخچه و درخواست‌ها را ببینید و روز عدم دسترس خود را ثبت کنید."}</p>
        </div>
        <div className="header-actions">
          <ProfileMenu isTeamAdmin={canManageTeam} />
          <button className="history-button sidebar-trigger" type="button" title="سوابق و درخواست‌ها" onClick={() => void loadHistory()}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
            <span>سوابق و درخواست‌ها</span>
          </button>
          {data && <Link className="history-button report-link" title="گزارش" href={`/teams/${teamId}/report`} prefetch={false}>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 4v16h16M7 15l4-5 4 3 5-7" /></svg>
            <span>گزارش</span>
          </Link>}
          {profile.isAdmin && <Link className="history-button admin-link" title="پنل مدیریت" href="/admin" prefetch>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="m14.7 6.3 3 3M5 19l3.5-.7L19 7.8a2.1 2.1 0 0 0-3-3L5.5 15.3 5 19Z" /><path d="m13 5 6 6" /></svg>
            <span>پنل مدیریت</span>
          </Link>}
          <NotificationBell /><ThemeToggle />
        </div>
      </header>

      <main id="main-content" className="page-shell" aria-busy={!data || loadingCalendar || loadedDraftKey !== workingKey || suggesting || exporting || uploadSubmitting}>
        <section className="upload-card team-source-card" aria-labelledby="team-source-title">
          <div className="section-heading upload-heading">
            <div>
              <p className="step-label">منبع اعضا</p>
              <h2 id="team-source-title">اعضای برنامه</h2>
              <p className="helper-text">{canManageTeam ? `گروه را انتخاب کنید و اعضای ${isMonitoring ? "C&M، CBS، CRM و Internal" : hasSecondLayer ? "L1 و L2" : "تیم"} را مدیریت کنید.` : `گروه را انتخاب کنید و تقویم و برنامه‌ی تیم را ببینید.`}</p>
            </div>
          </div>
          <div className="team-source-controls">
            <select className="team-select" aria-label="انتخاب گروه" value={teamId} onChange={(event) => changeTeam(event.target.value)}>
              {data?.teams.map((team) => <option key={team.id} value={team.id}>{team.name} — {team.world}</option>)}
            </select>
            <button className="members-button" type="button" onClick={() => setMembersOpen(true)} disabled={!data} title={canManageTeam ? "مدیریت اعضای تیم" : "مشاهده اعضای تیم"}>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M4 7h16M7 4v6m10-6v6M5 12h14v7H5zM8 15h.01M12 15h.01M16 15h.01" /></svg>
              <span>مدیریت اعضا</span>
            </button>
          </div>
        </section>

        {membersOpen && (
          <div className="members-modal-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setMembersOpen(false); }}>
            <section className="members-modal" role="dialog" aria-modal="true" aria-labelledby="members-title">
              <div className="drawer-header"><div><p className="step-label">مدیریت اعضا</p><h2 id="members-title">اعضای تیم</h2></div><button type="button" aria-label="بستن" onClick={() => setMembersOpen(false)}>×</button></div>
              <div className="member-tabs">{schema?.member_groups.map((group) => <button type="button" key={group.id} className={memberRole === group.id ? "active" : ""} onClick={() => setMemberRole(group.id)}>{group.label} ({numberFormatter.format((members[group.id] ?? []).length)})</button>)}</div>
              <p className="member-admin-help">{memberRole === "planners" ? "برنامه‌ریزان با ایمیل حساب سامانه و عضویت در همین تیم، مدیر تیم هستند و در شیفت‌ها قرار نمی‌گیرند. ثبت ایمیل الزامی است." : <><span>سپر</span> دسترسی مدیر تیم را با تطبیق دقیق ایمیل حساب فعال می‌کند.</>}</p>
              <div className="member-list">
                {(members[memberRole] ?? []).map((member) => <div className="member-row" key={member.id}>
                  <input aria-label="نام" placeholder="نام" value={member.firstName} readOnly={!canManageTeam} onChange={(event) => updateMember(member.id, "firstName", event.target.value)} />
                  <input aria-label="نام خانوادگی" placeholder="نام خانوادگی" value={member.lastName} readOnly={!canManageTeam} onChange={(event) => updateMember(member.id, "lastName", event.target.value)} />
                  <input aria-label="شماره تلفن" placeholder="912 000 0000" dir="ltr" value={member.phone} readOnly={!canManageTeam} onChange={(event) => updateMember(member.id, "phone", event.target.value)} />
                  <input aria-label="پیش‌شماره کشور" className="member-country-code" placeholder="+98" maxLength={8} inputMode="tel" dir="ltr" value={member.countryCode || "+98"} readOnly={!canManageTeam} onChange={(event) => updateMember(member.id, "countryCode", event.target.value)} />
                  <input aria-label="ایمیل" placeholder="name@example.com" type="email" dir="ltr" value={member.email} readOnly={!canManageTeam} onChange={(event) => updateMember(member.id, "email", event.target.value)} />
                  <button className={`member-admin-toggle${member.isAdmin ? " active" : ""}`} type="button" aria-pressed={member.isAdmin} aria-label={`${member.isAdmin ? "حذف" : "اعطای"} دسترسی مدیر تیم برای ${memberName(member) || "عضو جدید"}`} title={memberRole === "planners" ? "برنامه‌ریز مدیر همین تیم است" : !canManageTeam ? "فقط مشاهده" : member.email.trim() ? (member.isAdmin ? "مدیر تیم" : "تبدیل به مدیر تیم") : "ابتدا ایمیل را وارد کنید"} disabled={!canManageTeam || !member.email.trim() || memberRole === "planners"} onClick={() => toggleMemberAdmin(member.id)}>
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M12 3 5 6v5c0 4.6 2.9 8 7 10 4.1-2 7-5.4 7-10V6l-7-3Z" />{member.isAdmin && <path d="m8.5 12 2.2 2.2 4.8-5" />}</svg>
                    <span>{member.isAdmin ? "مدیر" : "کاربر"}</span>
                  </button>
                  <button className="member-remove" type="button" aria-label="حذف عضو" title="حذف عضو" disabled={!canManageTeam} onClick={() => removeMember(member.id)}>−</button>
                </div>)}
                {!(members[memberRole] ?? []).length && <p className="drawer-empty">عضوی ثبت نشده است.</p>}
              </div>
              {canManageTeam ? <div className="members-modal-actions"><button className="secondary-button" type="button" onClick={addMember}>افزودن عضو</button><button className="primary-button" type="button" onClick={saveMembers}>ذخیره اعضا</button></div> : <div className="members-modal-actions"><span className="read-only-note">فهرست اعضای این تیم فقط برای مشاهده است.</span></div>}
            </section>
          </div>
        )}

        {!data || !period || !calendar ? (
          <section className={`loading-card${fileState === "error" ? " error" : ""}`} role="status">
            <div className="loading-content">
              {fileState === "error" ? (
                <svg className="status-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                  <circle cx="12" cy="12" r="9" /><path d="M12 7v6M12 17h.01" />
                </svg>
              ) : <span className="loading-spinner" aria-hidden="true" />}
              <div>
                <strong>{fileState === "error" ? "ارتباط با سرویس برقرار نشد" : "در حال آماده‌سازی برنامه"}</strong>
                <span>{fileState === "error" ? fileMessage : "اطلاعات اعضا و تقویم در حال دریافت است…"}</span>
              </div>
            </div>
            {fileState === "error" && (
              <button className="retry-button" type="button" onClick={() => setReloadKey((value) => value + 1)}>
                تلاش دوباره
              </button>
            )}
          </section>
        ) : (
          <>
            {canManageTeam && (
              <section className="planning-mode-card" aria-labelledby="planning-mode-title">
                <div className="planning-mode-heading">
                  <div><p className="step-label">روش آماده‌سازی</p><h2 id="planning-mode-title">برنامه را چگونه می‌سازید؟</h2></div>
                </div>
                <div className="planning-mode-options" role="radiogroup" aria-label="روش آماده‌سازی برنامه">
                  <button className={`planning-mode-option${planningMode === "planner" ? " active" : ""}`} type="button" role="radio" aria-checked={planningMode === "planner"} onClick={() => choosePlanningMode("planner")}>
                    <span className="planning-mode-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M4 6h16M4 12h10M4 18h7" /><path d="m16 17 2 2 4-4" /></svg></span>
                    <span><strong>ساخت در سامانه</strong><small>تکمیل خودکار یا انتخاب دستی اعضا</small></span>
                    <i aria-hidden="true" />
                  </button>
                  <button className={`planning-mode-option${planningMode === "excel" ? " active" : ""}`} type="button" role="radio" aria-checked={planningMode === "excel"} onClick={() => choosePlanningMode("excel")}>
                    <span className="planning-mode-icon excel"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M6 3h9l3 3v15H6z" /><path d="M15 3v4h4M9 11l6 6m0-6-6 6" /></svg></span>
                    <span><strong>بارگذاری فایل اکسل</strong><small>فایل تکمیل‌شده‌ی قالب همین تیم</small></span>
                    <i aria-hidden="true" />
                  </button>
                </div>
              </section>
            )}

            <section className="control-card" aria-labelledby="period-title">
              <div className="section-heading">
                <div><p className="step-label">مرحله ۱</p><h2 id="period-title">بازه‌ی برنامه</h2></div>
                <p className={`period-summary${loadingCalendar ? " loading" : ""}`}>
                  {loadingCalendar && <span className="mini-spinner" aria-hidden="true" />}
                  {loadingCalendar ? "در حال بروزرسانی" : calendar.title}
                </p>
              </div>
              <div className="controls-grid">
                <label className="field"><span>سال شروع</span><input type="text" inputMode="numeric" value={numberFormatter.format(period.year)} onChange={(event) => updatePeriod("year", parsePersianNumber(event.target.value))} /></label>
                <label className="field"><span>ماه شروع</span><select value={period.month} onChange={(event) => updatePeriod("month", Number(event.target.value))}>{data.period_months.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
                <label className="field"><span>روز شروع</span><input type="text" inputMode="numeric" value={numberFormatter.format(period.day)} onChange={(event) => updatePeriod("day", parsePersianNumber(event.target.value))} /></label>
                <label className="field"><span>تعداد روزها</span><input type="text" inputMode="numeric" value={numberFormatter.format(period.count)} onChange={(event) => { countTouched.current = true; updatePeriod("count", parsePersianNumber(event.target.value)); }} /></label>
              </div>
              <p className="helper-text">بازه می‌تواند از یک ماه وارد ماه بعد شود؛ مثل روز ۱۶ شهریور تا ۱۵ مهر.</p>
            </section>

            {planningMode === "planner" ? <>
            <section className="schedule-section" aria-labelledby="schedule-title">
              <div className="section-heading schedule-heading">
                <div><p className="step-label">مرحله ۲</p><h2 id="schedule-title">انتخاب اعضای آنکال</h2></div>
                <div className="schedule-actions">
                  <div className="legend" aria-label="راهنمای جدول‌ها">{isMonitoring ? <><span><i className="legend-dot morning" />صبح</span><span><i className="legend-dot night" />شب</span></> : assignmentRoles.map((role, index) => <span key={role.id}><i className={`legend-dot ${index ? "l2-dot" : "l1-dot"}`} />{role.label}</span>)}</div>
                  <button className="auto-fill-button" type="button" onClick={() => void autoFill()} disabled={!canManageTeam || loadingCalendar || exporting || suggesting || Boolean(calendarError)} title={canManageTeam ? "تکمیل خودکار برنامه" : "فقط مدیر تیم می‌تواند برنامه را تکمیل کند"}>
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M4 6h16M4 12h10M4 18h7M16 17l2 2 4-4" /></svg>
                    <span>{suggesting ? "در حال محاسبه…" : "تکمیل خودکار"}</span>
                  </button>
                  {canManageTeam && <button className={`save-draft-button${draftDirty ? " dirty" : ""}`} type="button" onClick={() => void saveDraft()} disabled={loadingCalendar || draftSaving || requestSubmitting || uploadSubmitting || Boolean(calendarError)} title="ذخیره برنامه این ماه در سامانه">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M5 4h12l2 2v14H5z" /><path d="M8 4v6h8V4M8 20v-6h8v6" /></svg>
                    <span>{draftSaving ? "در حال ذخیره…" : draftDirty ? "ذخیره تغییرات" : "ذخیره برنامه"}</span>
                  </button>}
                </div>
              </div>
              <p className="sequence-note">{canManageTeam ? `برنامه ذخیره‌شده‌ی هر ماه خودکار نمایش داده می‌شود؛ برای ساخت یا بازسازی برنامه، «تکمیل خودکار» را بزنید.${draftSavedAt ? ` آخرین ذخیره: ${formatClock(draftSavedAt)}` : ""}` : "برنامه ذخیره‌شده‌ی تیم فقط برای مشاهده است؛ تغییر مسئول هر روز فقط برای مدیر تیم و مدیر سامانه فعال است."}</p>
              <div className="holiday-panel">
                <div className="holiday-panel-heading">
                  <CalendarZodiac month={calendar.period_month}>
                    <div className="holiday-panel-copy">
                      <strong><svg className="calendar-title-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="3" /><path d="M7 3v4M17 3v4M3 11h18m-12 4 2 2 4-4" /></svg>تقویم برنامه</strong>
                      <span>{profile.isAdmin ? "برای انتخاب مسئول روی روز کلیک کنید؛ برای درخواست عدم آنکالي یا تغییر تعطیلی، کلیک راست کنید." : canManageTeam ? "برای انتخاب مسئول روی روز کلیک کنید؛ برای درخواست عدم آنکالي، کلیک راست کنید." : "تقویم تعطیلات برای همه مشترک است؛ برای ثبت درخواست عدم آنکالي، روی روز موردنظر کلیک راست کنید."}</span>
                    </div>
                  </CalendarZodiac>
                </div>
                <div className="calendar-board">
                  <div className="calendar-guide" aria-label="راهنمای تقویم">
                    <strong>راهنما</strong>
                    <div className="calendar-guide-items">
                      {Array.from(new Set(calendar.days.map((day) => Number(day.jalali.split("/")[1])))).map((month) => (
                        <span key={month}><i className={`calendar-guide-swatch month-tone-${month}`} />{data.months.find(([value]) => value === month)?.[1] ?? "ماه"}</span>
                      ))}
                      <span><i className="calendar-guide-swatch today" />امروز</span>
                      <span><i className="calendar-guide-swatch past" />روز گذشته · فقط مشاهده</span>
                      <span><i className="calendar-guide-swatch own-oncall" aria-hidden="true">✦</i>آنکال من</span>
                      <span><i className="calendar-guide-swatch holiday" />تعطیل / آخر هفته</span>
                      <span><i className="calendar-guide-marker">!</i>درخواست عدم آنکالي</span>
                      <span><i className="calendar-guide-marker preferred-request">+</i>درخواست آنکالی</span>
                      {isMonitoring && <span><i className="calendar-guide-marker pair">i</i>کنار هم بودن / نبودن</span>}
                      <span><i className="calendar-guide-marker assignment"><AssignmentIcon /></i>مسئول آنکال</span>
                    </div>
                  </div>
                <div className="holiday-days" aria-label="تقویم روزهای تعطیل و درخواست عدم آنکالي">
                  {calendar.days.map((calendarDay, calendarIndex) => {
                    const selected = holidays.includes(calendarDay.jalali);
                    const personalOncall = personalDays.has(calendarIndex);
                    const dayNotes = activeAvailabilityNotes.filter((note) => note.date === calendarDay.jalali);
                    const dayPreferred = activePreferredNotes.filter(note => note.date === calendarDay.jalali);
                    const preferredSummary = dayPreferred.map(note => `${note.member_name}${isMonitoring ? ` (${note.shift === "morning" ? "صبح" : note.shift === "night" ? "شب" : "تمام روز"})` : ""}${note.description ? `: ${note.description}` : ""}`).join("\n");
                    const noteSummary = dayNotes.map((note) => `${note.member_name}${isMonitoring ? ` (${note.shift === "morning" ? "صبح" : note.shift === "night" ? "شب" : "تمام روز"})` : ""}: ${note.description}`).join("\n");
                    const dayPairs = isMonitoring && loadedDraftKey === workingKey ? monitoringPairsForDate(monitoringOptions.pairs, calendarDay.jalali) : [];
                    const pairSummary = dayPairs.map(rule => `${rule.kind === "together" ? "کنار هم بودن" : "کنار هم نبودن"}: ${rule.first} و ${rule.second} (${pairShiftLabel(rule)} · ${rule.date ? "همین روز" : "کل دوره"})`).join("\n");
                    const dayAssignments = assignmentRoles.map((role) => ({ role, person: (data.users[role.id] ?? []).find((person) => person.value === assignments[role.id]?.[calendarIndex]) })).filter((item) => item.person);
                    const assignmentSummary = dayAssignments.map((item) => `${isMonitoring ? `${item.role.shift === "morning" ? "صبح" : "شب"} · ` : ""}${item.role.label}: ${item.person?.label}`).join("، ");
                    const calendarMonth = Number(calendarDay.jalali.split("/")[1]);
                    const previousMonth = calendarIndex > 0 ? Number(calendar.days[calendarIndex - 1].jalali.split("/")[1]) : 0;
                    const monthChanged = calendarIndex === 0 || calendarMonth !== previousMonth;
                    return (
                      <button className={`${selected ? "selected " : ""}${calendarDay.is_today ? "today " : ""}${calendarDay.is_past ? "past " : ""}${personalOncall ? "own-oncall " : ""}${canManageTeam && !calendarDay.is_past ? "editable " : ""}month-tone-${calendarMonth}`} type="button" key={calendarDay.jalali} aria-current={calendarDay.is_today ? "date" : undefined} aria-disabled={calendarDay.is_past || undefined} aria-label={[calendarDay.label, calendarDay.is_today && "امروز", calendarDay.is_past && "روز گذشته؛ فقط مشاهده", personalOncall && "آنکال شما", assignmentSummary && `مسئول: ${assignmentSummary}`, noteSummary && `درخواست عدم آنکالي: ${noteSummary}`, preferredSummary && `درخواست آنکالی: ${preferredSummary}`, pairSummary && `قوانین یک شیفت: ${pairSummary}`].filter(Boolean).join(" — ")} onFocus={(event) => fitCalendarTooltips(event.currentTarget)} onClick={() => openDayAssignment(calendarDay, calendarIndex)} onContextMenu={(event) => {
                        event.preventDefault();
                        if (calendarDay.is_past) return;
                        const menuWidth = Math.min(248, window.innerWidth - 16);
                        const menuHeight = profile.isAdmin ? 222 : 174;
                        setCalendarMenu({
                          day: calendarDay,
                          x: Math.max(8, Math.min(event.clientX, window.innerWidth - menuWidth - 8)),
                          y: Math.max(8, Math.min(event.clientY, window.innerHeight - menuHeight - 8)),
                        });
                      }}>
                        {(personalOncall || dayAssignments.length > 0 || dayNotes.length > 0 || dayPreferred.length > 0 || dayPairs.length > 0) && <span className="calendar-day-markers" aria-hidden="true">
                        {personalOncall && <span className="own-oncall-marker" title="آنکال شما">✦</span>}
                        {dayAssignments.length > 0 && (
                          <span className="assignment-day-marker" aria-hidden="true" onMouseEnter={(event) => fitCalendarTooltips(event.currentTarget)}>
                            <AssignmentIcon />
                            <span className={`availability-day-tooltip assignment-day-tooltip${isMonitoring ? " monitoring-assignment-tooltip" : ""}`} role="tooltip">
                              <strong>مسئول آنکال</strong>
                              {isMonitoring ? (
                                <span className="monitoring-tooltip-columns">
                                  {(['morning', 'night'] as const).map((shift) => {
                                    const shiftAssignments = dayAssignments.filter((item) => item.role.shift === shift);
                                    return (
                                      <span className={`monitoring-tooltip-column ${shift}`} key={shift}>
                                        <strong>{shift === 'morning' ? 'شیفت صبح' : 'شیفت شب'}</strong>
                                        {shiftAssignments.length > 0 ? shiftAssignments.map((item) => <span key={item.role.id}><b>{item.role.label}</b><small>{item.person?.label}</small></span>) : <small className="monitoring-tooltip-empty">انتخاب نشده</small>}
                                      </span>
                                    );
                                  })}
                                </span>
                              ) : dayAssignments.map((item) => <span key={item.role.id}><b>{item.role.label}</b><small>{item.person?.label}</small></span>)}
                            </span>
                          </span>
                        )}
                        {dayNotes.length > 0 && (
                          <span className="availability-day-marker" aria-hidden="true" onMouseEnter={(event) => fitCalendarTooltips(event.currentTarget)}>
                            !
                            <span className="availability-day-tooltip" role="tooltip">
                              <strong>درخواست عدم آنکالي اعضا</strong>
                              {dayNotes.map((note) => <span key={note.id}><b>{note.member_name}</b><small>{isMonitoring && `${note.shift === "morning" ? "صبح" : note.shift === "night" ? "شب" : "تمام روز"}: `}{note.description}</small></span>)}
                            </span>
                          </span>
                        )}
                        {dayPreferred.length > 0 && <span className="availability-day-marker preferred-request" aria-hidden="true" onMouseEnter={event => fitCalendarTooltips(event.currentTarget)}>
                          +
                          <span className="availability-day-tooltip pair-day-tooltip" role="tooltip"><strong>درخواست آنکالی</strong>
                            {dayPreferred.map(note => <span key={note.id}><b>{note.member_name}</b><small>{isMonitoring && `${note.shift === "morning" ? "صبح" : note.shift === "night" ? "شب" : "تمام روز"} · `}{note.description || "ترجیح برای آنکالی در این روز"}</small></span>)}
                          </span>
                        </span>}
                        {dayPairs.length > 0 && <span className="availability-day-marker pair-day-marker" aria-hidden="true" onMouseEnter={event => fitCalendarTooltips(event.currentTarget)}>
                          i
                          <span className="availability-day-tooltip pair-day-tooltip" role="tooltip">
                            <strong>قوانین چیدمان · یک شیفت</strong>
                            {dayPairs.map((rule, index) => <span key={index}><b>{rule.kind === "together" ? "کنار هم بودن" : "کنار هم نبودن"}</b><small>{rule.first} و {rule.second}</small><small>{pairShiftLabel(rule)} · {rule.date ? "فقط این روز" : "کل دوره"}</small></span>)}
                          </span>
                        </span>}
                        </span>}
                        {monthChanged && <em>{data.months.find(([value]) => value === calendarMonth)?.[1]}</em>}
                        <i className="today-label">{calendarDay.is_today ? "امروز" : ""}</i>
                        <span>{calendarDay.label.split("،")[0]}</span><b>{numberFormatter.format(calendarDay.excel_day)}</b><small>{calendarDay.holiday_reason ?? ""}</small>
                        {(dayPairs.length > 0 || dayPreferred.length > 0) && <span className={`availability-day-tooltip pair-day-tooltip calendar-focus-tooltip${dayPairs.length ? "" : " preferred-request"}`} role="tooltip" aria-hidden="true">
                          <strong>اطلاعات روز</strong>
                          {pairSummary && <span><b>کنار هم بودن / نبودن</b><small>{pairSummary}</small></span>}
                          {preferredSummary && <span><b>درخواست آنکالی</b><small>{preferredSummary}</small></span>}
                          {noteSummary && <span><b>درخواست عدم آنکالی</b><small>{noteSummary}</small></span>}
                          {assignmentSummary && <span><b>مسئول آنکال</b><small>{assignmentSummary}</small></span>}
                        </span>}
                      </button>
                    );
                  })}
                </div>
                </div>
              </div>
              {activeAvailabilityNotes.length > 0 && (
                              <aside className="availability-summary" aria-label="یادداشت‌های درخواست عدم آنکالي اعضا">
                              <strong>یادداشت توزیع · درخواست عدم آنکالي اعضا</strong>
                  <ul>{activeAvailabilityNotes.map((note) => <li key={note.id}><b>{note.member_name}</b> · {formatJalali(note.date)}{isMonitoring && ` (${note.shift === "morning" ? "صبح" : note.shift === "night" ? "شب" : "تمام روز"})`}: {note.description}</li>)}</ul>
                </aside>
              )}
              {activePreferredNotes.length > 0 && <aside className="availability-summary preferred-request" aria-label="درخواست‌های آنکالی اعضا"><strong>درخواست آنکالی · ترجیح روز</strong>
                <ul>{activePreferredNotes.map(note => <li key={note.id}><b>{note.member_name}</b> · {formatJalali(note.date)}{isMonitoring && ` (${note.shift === "morning" ? "صبح" : note.shift === "night" ? "شب" : "تمام روز"})`}{note.description && `: ${note.description}`}</li>)}</ul>
              </aside>}
              {fairnessNotes.length > 0 && complete && loadedDraftKey === workingKey && !loadingCalendar && !suggesting && (
                <aside className="fairness-notes" aria-label="یادداشت‌های توزیع آنکال">
                  <strong>یادداشت توزیع · تاریخچه</strong>
                  <ul>{fairnessNotes.map((note) => <li key={note}>{note}</li>)}</ul>
                </aside>
              )}
              {calendarError && <div className="alert" role="alert">{calendarError}</div>}
              {calendar?.submission_closed && <div className="alert" role="status">مهلت این ماه گزارش پایان یافته است؛ ارسال نسخه جدید امکان‌پذیر نیست.</div>}
              {isMonitoring && schema ? <MonitoringScheduleTable calendar={calendar} schema={schema} users={data.users} assignments={assignments} readOnly={!canManageTeam} onChange={updateAssignment} onSave={() => void saveDraft()} saving={draftSaving || requestSubmitting || uploadSubmitting || loadingCalendar} options={monitoringOptions} onOptionsChange={value => { setMonitoringOptions(value); setDraftDirty(true); setFairnessNotes([]); }} busy={suggesting || draftSaving || loadingCalendar} /> : <div className={`tables-grid${hasSecondLayer ? "" : " single-layer-grid"}`}>{assignmentRoles.map((role) => <ScheduleTable key={role.id} role={role.id} roleLabel={role.label} calendar={calendar} users={data.users[role.id] ?? []} assignments={assignments[role.id] ?? []} readOnly={!canManageTeam} onChange={(index, value) => updateAssignment(role.id, index, value)} />)}</div>}
            </section>

            <section className="export-card" aria-labelledby="export-title">
              <div>
                <p className="step-label">مرحله ۳</p><h2 id="export-title">دریافت برنامه</h2>
                <p id="export-status">{canManageTeam ? (suggesting ? "در حال محاسبه‌ی توزیع منصفانه…" : ready ? "برنامه آماده است؛ می‌توانید درخواست را ارسال یا فایل اکسل را دانلود کنید." : `هنوز ${numberFormatter.format(calendar.days.length * assignmentRoles.length - selectedCount)} انتخاب باقی مانده است.`) : "این برنامه برای مشاهده‌ی تیم است؛ ارسال درخواست و دانلود فایل فقط برای مدیر تیم فعال است."}</p>
                <p className="privacy-note"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="2" /><path d="M8 10V7a4 4 0 0 1 8 0v3" /></svg>فایل در لحظه ساخته می‌شود؛ ثبت تاریخچه فقط با خروجی نهایی در پنل مدیریت انجام می‌شود.</p>
              </div>
              <div className="export-actions">
                {canManageTeam && <button className="submit-button" type="button" disabled={!ready || calendar?.submission_closed || requestSubmitting || draftSaving} onClick={() => void submitRequest()}>
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M4 12h16M12 4l8 8-8 8" /></svg>
                  <span>{requestSubmitting ? "در حال ارسال…" : "ارسال درخواست به مسئول دفتر زيرساخت"}</span>
                </button>}
                {canManageTeam && <button className="primary-button" type="button" disabled={!ready} onClick={exportWorkbook}>
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2" /></svg>
                  <span>{exporting ? "در حال ساخت فایل…" : "دانلود فایل اکسل"}</span>
                </button>}
                {!canManageTeam && <span className="read-only-note">دسترسی شما فقط مشاهده و ثبت درخواست عدم آنکالي است.</span>}
              </div>
            </section>
            </> : (
              <section className="excel-upload-card" aria-labelledby="excel-upload-title">
                <div className="section-heading excel-upload-heading">
                  <div><p className="step-label">مرحله ۲</p><h2 id="excel-upload-title">بارگذاری برنامه‌ی تکمیل‌شده</h2><p className="helper-text">فایل تکمیل‌شده‌ی این تیم را انتخاب و مستقیم برای بررسی ارسال کنید.</p></div>
                  <button className="template-download-button" type="button" onClick={() => void downloadTeamTemplate()} disabled={templateDownloading || loadingCalendar}>
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14" /></svg>
                    <span>{templateDownloading ? "در حال دریافت…" : "دانلود قالب این تیم"}</span>
                  </button>
                </div>
                <div className={`excel-dropzone${uploadDragging ? " dragging" : ""}${uploadedWorkbook ? " has-file" : ""}`} onDragEnter={(event) => { event.preventDefault(); setUploadDragging(true); }} onDragOver={(event) => { event.preventDefault(); setUploadDragging(true); }} onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setUploadDragging(false); }} onDrop={(event) => { event.preventDefault(); chooseWorkbook(event.dataTransfer.files[0] ?? null); }}>
                  <input ref={uploadInput} id="completed-team-workbook" className="visually-hidden" type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" onChange={(event) => chooseWorkbook(event.currentTarget.files?.[0] ?? null)} />
                  <label htmlFor="completed-team-workbook">
                    <span className="excel-drop-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">{uploadedWorkbook ? <><path d="M5 12.5 9.2 17 19 7" /></> : <><path d="M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5" /><path d="M5 14v5h14v-5" /></>}</svg></span>
                    {uploadedWorkbook ? <span><strong>{uploadedWorkbook.name}</strong><small>{fileSize(uploadedWorkbook.size)} · آماده‌ی ارسال</small></span> : <span><strong>فایل اکسل را اینجا رها کنید</strong><small>یا برای انتخاب فایل کلیک کنید · حداکثر ۱۰ مگابایت</small></span>}
                  </label>
                  {uploadedWorkbook && <button className="excel-file-remove" type="button" onClick={() => { setUploadedWorkbook(null); if (uploadInput.current) uploadInput.current.value = ""; }}>انتخاب فایل دیگر</button>}
                </div>
                <div className="excel-upload-footer">
                  <ul className="excel-upload-checks"><li>تیم: <b>{data.teams.find((team) => team.id === teamId)?.name}</b></li><li>بازه: <b>{calendar.title}</b></li><li>فرمت: <b>xlsx</b></li></ul>
                  <button className="primary-button excel-submit-button" type="button" disabled={!uploadReady || draftSaving || requestSubmitting} onClick={() => void submitUploadedRequest()}>
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M4 12h16M12 4l8 8-8 8" /></svg>
                    <span>{uploadSubmitting ? "در حال ارسال…" : "ارسال درخواست به مسئول دفتر زيرساخت"}</span>
                  </button>
                </div>
                {calendarError && <div className="alert" role="alert">{calendarError}</div>}
              {calendar?.submission_closed && <div className="alert" role="status">مهلت این ماه گزارش پایان یافته است؛ ارسال نسخه جدید امکان‌پذیر نیست.</div>}
              </section>
            )}
          </>
        )}
      </main>
      {sidebarOpen && sidebarTab === "history" && (
        <div className="drawer-layer" role="presentation" onMouseDown={(event) => {
          if (event.target === event.currentTarget) { setSidebarOpen(false); setHistoryOpen(false); }
        }}>
          <aside className="history-drawer" role="dialog" aria-modal="true" aria-labelledby="history-title">
            <div className="drawer-header">
              <div><p className="step-label">خروجی‌های نهایی ثبت‌شده توسط مدیر سامانه</p><h2 id="history-title">تاریخچه‌ی آنکال</h2></div>
              <button type="button" aria-label="بستن تاریخچه" onClick={() => { setSidebarOpen(false); setHistoryOpen(false); }}>×</button>
            </div>
            {sidebarTabs("history")}
            <div className="history-list">
              {historyLoading ? <div className="drawer-empty"><span className="loading-spinner" />در حال دریافت تاریخچه…</div>
                : historyItems.length === 0 ? <div className="drawer-empty">هنوز برنامه‌ای ثبت نشده است.</div>
                  : historyItems.map((item) => (
                    <article className="history-item" key={item.id}>
                      <div className="history-item-heading">
                        <div><strong>خروجی نهایی همه تیم‌ها</strong><span>{item.title} · {formatJalali(item.start)} · {numberFormatter.format(item.count)} روز</span></div>
                        <span className="submitted">نسخه {numberFormatter.format(item.revision)}</span>
                      </div>
                      <div className="history-footer">
                        <a className="history-download" href={item.xlsx_download_url} download={item.xlsx_filename} onClick={(event) => { event.preventDefault(); void downloadAuthenticatedFile(item.xlsx_download_url, item.xlsx_filename, "دانلود اکسل نهایی انجام نشد."); }}>دانلود اکسل نهایی</a>
                        <a className="history-download" href={item.pdf_download_url} download={item.pdf_filename} onClick={(event) => { event.preventDefault(); void downloadAuthenticatedFile(item.pdf_download_url, item.pdf_filename, "دانلود PDF نهایی انجام نشد."); }}>دانلود PDF نهایی</a>
                      </div>
                      <time className="history-time" dateTime={item.created_at}>{new Date(item.created_at).toLocaleString("fa-IR")}</time>
                    </article>
                  ))}
            </div>
          </aside>
        </div>
      )}
      {sidebarOpen && sidebarTab === "requests" && (
        <div className="drawer-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) { setSidebarOpen(false); setRequestsOpen(false); } }}>
          <aside className="history-drawer requests-drawer" role="dialog" aria-modal="true" aria-labelledby="requests-title">
            <div className="drawer-header">
              <div><p className="step-label">ارسال و بررسی</p><h2 id="requests-title">درخواست‌های آنکال</h2></div>
              <button type="button" aria-label="بستن درخواست‌ها" onClick={() => { setSidebarOpen(false); setRequestsOpen(false); }}>×</button>
            </div>
            {sidebarTabs("requests")}
            <div className="history-list">
              {requestsLoading ? <div className="drawer-empty"><span className="loading-spinner" />در حال دریافت درخواست‌ها…</div>
                : requestItems.length === 0 ? <div className="drawer-empty">هنوز درخواستی ثبت نشده است.</div>
                  : requestItems.map((item) => (
                    <article id={`request-${item.id}`} className={`history-item request-item ${item.status}`} key={item.id} role="button" tabIndex={0} aria-expanded={requestFlowId === item.id} onClick={() => void toggleRequestFlow(item.id)} onKeyDown={(event) => { if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); void toggleRequestFlow(item.id); } }}>
                      <div className="history-item-heading"><div><strong>{item.team_name}</strong><span>نسخه {numberFormatter.format(item.revision)} · {formatJalali(item.start)} · {numberFormatter.format(item.count)} روز</span></div><span className={`request-status ${item.status}`}>{item.status === "pending" ? "در انتظار بررسی" : item.status === "approved" ? "تأییدشده" : item.status === "rejected" ? "ردشده" : item.status === "deleted" ? "حذف‌شده" : item.status === "superseded" ? "نسخه پیشین" : "ثبت‌شده"}</span></div>
                      <div className="request-origin-line"><p className="requester-line">{item.requester_name}{item.requester_email ? ` · ${item.requester_email}` : ""}</p><span className={`request-source-badge ${item.source}`}>{item.source === "excel" ? "ارسال با فایل اکسل" : "ساخته‌شده در سایت"}</span></div>
                      <time className="request-time" dateTime={item.created_at}><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5" /><path d="M12 7v5l3 2" /></svg><span>ساعت {formatClock(item.created_at)}</span></time>
                      {item.review_note && <p className={`request-note ${item.status}`}>{item.review_note}</p>}
                      <div className="history-footer">
                        <a className="history-download" href={item.download_url} onClick={(event) => { event.preventDefault(); event.stopPropagation(); void downloadRequest(item.id, item.xlsx_filename); }}>دانلود Excel این درخواست</a>
                        {profile.isAdmin && item.status === "pending" && !item.submission_closed && <><button className="request-approve" type="button" onClick={(event) => { event.stopPropagation(); void reviewRequest(item.id, "approved"); }}>تأیید</button><button className="request-reject" type="button" onClick={(event) => { event.stopPropagation(); void reviewRequest(item.id, "rejected"); }}>رد درخواست</button></>}
                        {canManageTeam && item.status === "pending" && <button className="history-delete" type="button" onClick={(event) => { event.stopPropagation(); setConfirmation({ title: "حذف درخواست", description: "این درخواست با وضعیت «حذف‌شده» در فهرست باقی می‌ماند و دیگر قابل بررسی نیست.", confirmLabel: "حذف درخواست", action: () => deleteRequest(item.id) }); }}>حذف درخواست</button>}
                      </div>
                      {requestFlowId === item.id && <div className="request-flow" onClick={(event) => event.stopPropagation()}><div className="request-flow-heading"><strong>روند درخواست</strong><span>{requestFlowLoading === item.id ? "در حال دریافت…" : `${numberFormatter.format((requestFlow[item.id] ?? []).length)} رویداد`}</span></div>{requestFlowLoading === item.id ? <div className="request-flow-loading"><span className="loading-spinner" />در حال دریافت روند…</div> : (requestFlow[item.id] ?? []).map((event) => <div className="request-event" key={event.id}><span className={`request-event-dot ${event.type}`} /><div><strong>{event.type === "imported" ? "ورود داده‌های دبیرخانه" : event.type === "created" ? "ارسال درخواست" : event.type === "approved" ? "تأیید درخواست" : event.type === "rejected" ? "رد درخواست" : event.type === "deleted" ? "حذف درخواست" : event.type === "superseded" ? "جایگزینی با نسخه جدید" : event.type === "finalized" ? "ثبت در تاریخچه" : event.type === "history_deleted" ? "حذف نسخه تاریخچه" : event.type === "mattermost_sent" ? "ارسال به Mattermost" : event.type}</strong><small>{event.actor_name} · {new Date(event.created_at).toLocaleString("fa-IR")}</small>{event.note && <p>{event.note}</p>}</div></div>)}</div>}
                      <time className="history-time" dateTime={item.created_at}>{new Date(item.created_at).toLocaleString("fa-IR")}</time>
                    </article>
                  ))}
            </div>
          </aside>
        </div>
      )}
      {sidebarOpen && (sidebarTab === "availability" || sidebarTab === "preferred") && (
        <div className="drawer-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSidebarOpen(false); }}>
          <aside className={`history-drawer availability-drawer${availabilityKind === "preferred" ? " preferred-request" : ""}`} role="dialog" aria-modal="true" aria-labelledby="availability-title">
            <div className="drawer-header">
              <div><p className="step-label">اطلاعات تیم</p><h2 id="availability-title">{availabilityLabel} اعضای آنکال</h2></div>
              <button type="button" aria-label={`بستن اطلاعات ${availabilityLabel}`} onClick={() => setSidebarOpen(false)}>×</button>
            </div>
            {sidebarTabs(sidebarTab)}
            <div className="availability-sidebar-content">
              <div className="availability-sidebar-heading"><p>تیم فعال: <strong>{data?.teams.find((team) => team.id === teamId)?.name ?? teamId}</strong></p><button className="availability-add-button" type="button" onClick={() => setAvailabilityFormOpen((open) => !open)}>{availabilityFormOpen ? "بستن فرم" : "افزودن اطلاعات"}</button></div>
              {availabilityFormOpen && <form className="availability-form" onSubmit={(event) => { event.preventDefault(); void submitAvailability(); }}>
                <label className="availability-field"><span>همکار</span><select value={availabilityDraft.memberName} onChange={(event) => setAvailabilityDraft((current) => ({ ...current, memberName: event.target.value }))} disabled={!availabilityPeople.length || availabilitySubmitting} required><option value="">انتخاب همکار</option>{availabilityPeople.map((person) => <option key={person.value} value={person.value}>{personOptionLabel(person)}</option>)}</select></label>
                <div className="availability-date-fields">
                  <label className="availability-field"><span>سال</span><input type="text" inputMode="numeric" value={availabilityDraft.year ? numberFormatter.format(availabilityDraft.year) : ""} onChange={(event) => setAvailabilityDraft((current) => ({ ...current, year: parsePersianNumber(event.target.value) }))} required /></label>
                  <label className="availability-field"><span>ماه</span><select value={availabilityDraft.month} onChange={(event) => setAvailabilityDraft((current) => ({ ...current, month: Number(event.target.value) }))}>{data?.months.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
                  <label className="availability-field"><span>روز</span><input type="text" inputMode="numeric" value={availabilityDraft.day ? numberFormatter.format(availabilityDraft.day) : ""} onChange={(event) => setAvailabilityDraft((current) => ({ ...current, day: parsePersianNumber(event.target.value) }))} required /></label>
                </div>
                {isMonitoring && <label className="availability-field"><span>شیفت {availabilityLabel}</span><select aria-label={availabilityKind === "preferred" ? "شیفت درخواست آنکالی" : "شیفت عدم آنکالی"} value={availabilityDraft.shift} onChange={event => setAvailabilityDraft(current => ({ ...current, shift: event.target.value as AvailabilityDraft["shift"] }))}><option value="all">تمام روز</option><option value="morning">صبح</option><option value="night">شب</option></select></label>}
                <label className="availability-field"><span>توضیح{availabilityKind === "preferred" && " (اختیاری)"}</span><textarea value={availabilityDraft.description} placeholder={availabilityKind === "preferred" ? "توضیح دلخواه برای روز موردنظر..." : "دلیل درخواست عدم آنکالي یا محدودیت همکار را وارد کنید..."} onChange={(event) => setAvailabilityDraft((current) => ({ ...current, description: event.target.value }))} required={availabilityKind === "unavailable"} /></label>
                <p className="helper-text" role="status">در هر دوره می‌توانید تا {numberFormatter.format(dayRequestLimit)} روز ثبت کنید و {numberFormatter.format(Math.max(0, dayRequestLimit - availabilityUsage.used))} روز باقی مانده است.{availabilityLimitReached && " برای تغییر روز، ابتدا یک درخواست قبلی را حذف کنید."}</p>
                <button className="availability-submit" type="submit" disabled={availabilitySubmitting || availabilityLoading || availabilityLimitReached || !availabilityDraft.memberName || (availabilityKind === "unavailable" && !availabilityDraft.description.trim())}>{availabilitySubmitting ? "در حال ثبت…" : `ثبت ${availabilityLabel}`}</button>
              </form>}
              <p className="helper-text">این درخواست در تکمیل خودکار با حفظ سهم عادلانه، عدم آنکالی و استراحت بررسی می‌شود؛ ثبت آن برنامه فعلی را تغییر نمی‌دهد.</p>
              {availabilityLoading ? <div className="drawer-empty"><span className="loading-spinner" />در حال دریافت درخواست‌ها…</div> : listedAvailability.length === 0 ? <div className="availability-empty">برای این تیم هنوز {availabilityLabel} ثبت نشده است.</div> : <div className="availability-list">{listedAvailability.map((note) => <article className={`availability-item${note.is_expired ? " expired" : ""}`} key={note.id}><div><strong>{note.member_name}</strong><span>{formatJalali(note.date)}{isMonitoring && ` · ${note.shift === "morning" ? "صبح" : note.shift === "night" ? "شب" : "تمام روز"}`}{note.is_expired ? " · منقضی‌شده" : ""}</span></div><p>{note.description}</p><small>ثبت توسط {note.created_by_name || "کاربر تیم"} · {formatClock(note.created_at)}</small>{(note.can_delete || canManageTeam) && <button className="availability-delete" type="button" aria-label={`حذف اطلاعات ${note.member_name}`} onClick={() => setConfirmation({ title: "حذف اطلاعات عضو", description: `${availabilityLabel} ${note.member_name} حذف می‌شود.`, confirmLabel: "حذف اطلاعات", action: () => deleteAvailability(note.id) })}>−</button>}</article>)}</div>}
            </div>
          </aside>
        </div>
      )}
      {dayAssignment && canManageTeam && planningMode === "planner" && data && (
        <div className="rejection-modal-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setDayAssignment(null); }}>
          <section className={`rejection-modal day-assignment-modal${isMonitoring ? " monitoring-day-modal" : ""}`} role="dialog" aria-modal="true" aria-labelledby="day-assignment-title" onKeyDown={(event) => { if (event.key === "Escape") setDayAssignment(null); }}>
            <div className="rejection-modal-header">
              <div><span className="day-assignment-kicker">برنامه روزانه</span><h2 id="day-assignment-title">انتخاب مسئول آنکال</h2></div>
              <button className="rejection-close" type="button" aria-label="بستن" onClick={() => setDayAssignment(null)}>×</button>
            </div>
            <p className="day-assignment-date">{dayAssignment.day.label} · {formatJalali(dayAssignment.day.jalali)}{assignmentRoles.length > 1 && <small>{isMonitoring ? "پنج مسئول صبح و پنج مسئول شب در این روز فعال هستند." : "L1 و L2 هم‌زمان در این روز آنکال هستند."}</small>}</p>
            <form onSubmit={(event) => { event.preventDefault(); saveDayAssignment(); }}>
              <div className={`day-assignment-fields${isMonitoring ? " monitoring-day-fields" : ""}`}>
                {assignmentRoles.map((role, index) => <label key={role.id}><span>{isMonitoring ? `${role.shift === "morning" ? "صبح" : "شب"} · ${role.label}` : role.label}</span><select data-dialog-autofocus={index === 0 || undefined} value={dayAssignment.values[role.id] ?? ""} onChange={(event) => setDayAssignment((current) => current ? { ...current, values: { ...current.values, [role.id]: event.target.value } } : current)}><option value="">انتخاب نشده</option>{(data.users[role.id] ?? []).map((person) => <option key={person.value} value={person.value}>{personOptionLabel(person)}</option>)}</select></label>)}
              </div>
              <div className="rejection-modal-actions"><button className="rejection-cancel" type="button" onClick={() => setDayAssignment(null)}>انصراف</button><button className="approval-confirm" type="submit">ذخیره در برنامه</button></div>
            </form>
          </section>
        </div>
      )}
      {calendarMenu && (
        <div className="calendar-context-menu" style={{ left: `${calendarMenu.x}px`, top: `${calendarMenu.y}px` }} role="menu" onClick={(event) => event.stopPropagation()}>
          <strong>عملیات روز</strong>
          <span>{calendarMenu.day.label}</span>
          <button type="button" role="menuitem" onClick={() => reserveFromCalendar(calendarMenu.day)}>افزودن درخواست عدم آنکالي برای این روز</button>
          <button className="preferred-request" type="button" role="menuitem" onClick={() => reserveFromCalendar(calendarMenu.day, "preferred")}>افزودن درخواست آنکالی برای این روز</button>
          {profile.isAdmin && (
            <button className="calendar-holiday-action" type="button" role="menuitem" disabled={updatingHoliday} onClick={() => void setGlobalHoliday(calendarMenu.day, !calendarMenu.day.is_holiday)}>
              {updatingHoliday ? "در حال ثبت…" : calendarMenu.day.is_holiday ? "احتساب به عنوان روز عادی" : "احتساب به عنوان روز تعطیل"}
            </button>
          )}
        </div>
      )}
      {approvalId !== null && <div className="rejection-modal-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !approvalSubmitting) setApprovalId(null); }}><section className="rejection-modal approval-modal" role="dialog" aria-modal="true" aria-labelledby="approval-title"><div className="rejection-modal-header"><div><span className="approval-kicker">بررسی درخواست</span><h2 id="approval-title">تأیید درخواست</h2></div><button className="rejection-close" type="button" aria-label="بستن" disabled={approvalSubmitting} onClick={() => setApprovalId(null)}>×</button></div><p>آیا از تأیید این درخواست مطمئن هستید؟</p><div className="rejection-modal-actions"><button className="rejection-cancel" type="button" disabled={approvalSubmitting} onClick={() => setApprovalId(null)}>انصراف</button><button className="approval-confirm" type="button" disabled={approvalSubmitting} onClick={() => void submitApprovalRequest()}>{approvalSubmitting ? "در حال ثبت…" : "تأیید درخواست"}</button></div></section></div>}
      {rejection && <div className="rejection-modal-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !rejectionSubmitting) setRejection(null); }}><section className="rejection-modal" role="dialog" aria-modal="true" aria-labelledby="rejection-title"><div className="rejection-modal-header"><div><span className="rejection-kicker">بررسی درخواست</span><h2 id="rejection-title">رد درخواست</h2></div><button className="rejection-close" type="button" aria-label="بستن" disabled={rejectionSubmitting} onClick={() => setRejection(null)}>×</button></div><p className="rejection-help">دلیل رد این درخواست را برای تیم درخواست‌کننده بنویسید.</p><textarea data-dialog-autofocus value={rejection.reason} placeholder="دلیل رد درخواست را وارد کنید..." onChange={(event) => setRejection({ ...rejection, reason: event.target.value })} disabled={rejectionSubmitting} /><div className="rejection-modal-actions"><button className="rejection-cancel" type="button" disabled={rejectionSubmitting} onClick={() => setRejection(null)}>انصراف</button><button className="rejection-confirm" type="button" disabled={!rejection.reason.trim() || rejectionSubmitting} onClick={() => void submitRejection()}>{rejectionSubmitting ? "در حال ثبت…" : "رد درخواست"}</button></div></section></div>}
      {confirmation && <ConfirmDialog title={confirmation.title} description={confirmation.description} confirmLabel={confirmation.confirmLabel} busy={confirmationBusy} onCancel={closeConfirmation} onConfirm={() => void runConfirmation()} />}
      {toast && <div className="toast" role="status" aria-live="polite">{toast}</div>}
    </>
  );
}
