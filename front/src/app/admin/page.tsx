"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useAuth } from "../auth-provider";
import ConfirmDialog from "../confirm-dialog";
import { useDialog } from "../use-dialog";
import { useDataRefresh } from "../use-data-refresh";
import { AdminHeader, AdminNavigation } from "./admin-chrome";

type RequestStatus = "pending" | "approved" | "rejected" | "completed" | "deleted" | "superseded";
type RequestEvent = { id: number; type: string; actor_name: string; note: string; created_at: string };
type RequestItem = {
  id: number; team_id: string; team_name: string; title: string; start: string; count: number; status: RequestStatus;
  period_year: number; period_month: number; revision: number; submission_closed: boolean; mattermost_sent_at: string | null;
  mattermost_sent_channels: Record<string, string>;
  requester_name: string; requester_email: string; created_at: string; review_note: string; deleted_at: string | null;
  source: "planner" | "excel"; counts: Record<string, Record<string, number>>; download_url: string; xlsx_filename: string; events?: RequestEvent[];
};
type FinalHistoryItem = {
  id: number; year: number; month: number; title: string; start: string; count: number;
  period_year: number; period_month: number;
  revision: number; xlsx_placeholder: boolean; created_at: string; xlsx_download_url: string; pdf_download_url: string;
  xlsx_filename: string; pdf_filename: string;
};
type AdminTab = "requests" | "history";
type Confirmation = { title: string; description: string; confirmLabel: string; action: () => Promise<void> };
type Feedback = { text: string; isError?: boolean };
type MattermostConfig = { channels: { id: string; name: string }[]; default_channel_id: string; error?: string };

function failedMessage(error: unknown): Feedback {
  return { text: error instanceof Error ? error.message : "خطایی رخ داد. دوباره تلاش کنید.", isError: true };
}

const faNumber = new Intl.NumberFormat("fa-IR", { useGrouping: false });
const jalaliMonths = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"];

async function getError(response: Response, fallback: string) {
  try { const body = await response.json() as { detail?: string }; return new Error(body.detail || fallback); } catch { return new Error(fallback); }
}

function saveHex(value: string, filename: string, type: string) {
  const bytes = Uint8Array.from(value.match(/.{1,2}/g)?.map((part) => parseInt(part, 16)) ?? []);
  const url = URL.createObjectURL(new Blob([bytes], { type })); const link = document.createElement("a");
  link.href = url; link.download = filename; link.click(); setTimeout(() => URL.revokeObjectURL(url), 0);
}

function statusLabel(status: RequestStatus) {
  return status === "pending" ? "در انتظار" : status === "approved" ? "تأییدشده" : status === "rejected" ? "ردشده" : status === "deleted" ? "حذف‌شده" : status === "superseded" ? "نسخه پیشین" : "ثبت‌شده";
}
function eventLabel(type: string) { return type === "imported" ? "ورود داده‌های دبیرخانه" : type === "created" ? "ارسال درخواست" : type === "approved" ? "تأیید درخواست" : type === "rejected" ? "رد درخواست" : type === "deleted" ? "حذف درخواست" : type === "superseded" ? "جایگزینی با نسخه جدید" : type === "finalized" ? "ثبت در تاریخچه" : type === "history_deleted" ? "حذف نسخه تاریخچه" : type === "mattermost_sent" ? "ارسال به Mattermost" : type; }
function reportingMonthLabel(year: number, endMonth: number) {
  const startMonth = endMonth === 1 ? 12 : endMonth - 1;
  const startName = jalaliMonths[startMonth - 1] ?? faNumber.format(startMonth);
  const endName = jalaliMonths[endMonth - 1] ?? faNumber.format(endMonth);
  return `${startName} - ${endName} (${endName}) ${faNumber.format(year)}`;
}
function periodMonth(key: string) {
  const [year, month] = key.split("/").map(Number);
  return reportingMonthLabel(year, month);
}
function periodKey(item: Pick<RequestItem, "period_year" | "period_month">) { return `${item.period_year}/${String(item.period_month).padStart(2, "0")}`; }
function finalPeriodKey(item: Pick<FinalHistoryItem, "period_year" | "period_month">) { return `${item.period_year}/${String(item.period_month).padStart(2, "0")}`; }
function formatClock(value: string) { return new Date(value).toLocaleTimeString("fa-IR", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }); }

function monitoringCounts(counts: RequestItem["counts"], shift: "m" | "n") {
  const totals: Record<string, number> = {};
  for (const [role, people] of Object.entries(counts)) {
    if (!role.includes(`_${shift}`)) continue;
    for (const [name, count] of Object.entries(people)) totals[name] = (totals[name] ?? 0) + count;
  }
  return Object.entries(totals).map(([name, count]) => `${name.trim()} (${faNumber.format(count)})`).join(" · ");
}

export default function AdminPage() {
  const { ready, authFetch, profile } = useAuth();
  const [items, setItems] = useState<RequestItem[]>([]); const [loading, setLoading] = useState(true); const [message, setMessage] = useState<Feedback | null>(null);
  const [rejection, setRejection] = useState<{ id: number; reason: string } | null>(null); const [rejectionSubmitting, setRejectionSubmitting] = useState(false);
  const [approvalId, setApprovalId] = useState<number | null>(null); const [approvalSubmitting, setApprovalSubmitting] = useState(false);
  const [finalizingExport, setFinalizingExport] = useState(false); const [mattermostSending, setMattermostSending] = useState(false);
  const [mattermost, setMattermost] = useState<MattermostConfig>({ channels: [], default_channel_id: "" });
  const [channelId, setChannelId] = useState("");
  const [expandedId, setExpandedId] = useState<number | null>(null); const [flow, setFlow] = useState<Record<number, RequestEvent[]>>({}); const [flowLoading, setFlowLoading] = useState<number | null>(null);
  const [activeTab, setActiveTab] = useState<AdminTab>("requests");
  const [historyItems, setHistoryItems] = useState<FinalHistoryItem[]>([]); const [historyPeriods, setHistoryPeriods] = useState<string[]>([]); const [historyLoading, setHistoryLoading] = useState(false);
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null); const [confirmationBusy, setConfirmationBusy] = useState(false);
  const [creatingFiles, setCreatingFiles] = useState(false);
  const historyRequest = useRef(0);
  const requestsRequest = useRef(0);
  const flowRequest = useRef(0);
  const linkedRequestScrolled = useRef(false);

  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("tab") === "history") setActiveTab("history");
  }, []);

  const activeDialog = confirmation ? "confirm-dialog-title" : approvalId !== null ? "approval-title" : rejection ? "rejection-title" : null;
  useDialog(activeDialog ? `[aria-labelledby="${activeDialog}"]` : null, () => {
    if (confirmation) { if (!confirmationBusy) setConfirmation(null); }
    else if (approvalId !== null) { if (!approvalSubmitting) setApprovalId(null); }
    else if (rejection && !rejectionSubmitting) setRejection(null);
  });

  const load = useCallback(async (showLoading = true, background = false) => {
    const requestId = ++requestsRequest.current;
    if (showLoading) setLoading(true);
    try {
      const response = await authFetch("/api/requests", { cache: "no-store", signal: AbortSignal.timeout(15_000) });
      if (!response.ok) throw await getError(response, "دریافت درخواست‌ها انجام نشد.");
      const result = await response.json() as { items: RequestItem[]; mattermost?: MattermostConfig };
      if (requestId === requestsRequest.current) {
        setItems(current => JSON.stringify(current) === JSON.stringify(result.items) ? current : result.items);
        const config = result.mattermost ?? { channels: [], default_channel_id: "" };
        setMattermost(current => JSON.stringify(current) === JSON.stringify(config) ? current : config);
        setChannelId(current => config.channels.some(channel => channel.id === current) ? current : config.default_channel_id);
      }
    } catch (error) { if (background) throw error; if (requestId === requestsRequest.current) setMessage(failedMessage(error)); }
    finally { if (requestId === requestsRequest.current) setLoading(false); }
  }, [authFetch]);
  useEffect(() => { if (ready && profile.isAdmin) void load(); }, [ready, profile.isAdmin, load]);

  const loadHistory = useCallback(async (period?: string, background = false) => {
    const requestId = ++historyRequest.current;
    if (!background) setHistoryLoading(true);
    try {
      const [year, month] = period?.split("/") ?? [];
      const query = period ? `period_year=${year}&period_month=${month}` : "limit=100";
      const response = await authFetch(`/api/final-exports?${query}`, { cache: "no-store", signal: AbortSignal.timeout(15_000) });
      if (!response.ok) throw await getError(response, "دریافت تاریخچه انجام نشد.");
      const result = await response.json() as { items: FinalHistoryItem[]; periods: { period_year: number; period_month: number }[] };
      if (requestId !== historyRequest.current) return;
      setHistoryItems(result.items);
      setHistoryPeriods(result.periods.map((value) => finalPeriodKey(value)));
    } catch (error) { if (background) throw error; if (requestId === historyRequest.current) setMessage(failedMessage(error)); }
    finally { if (requestId === historyRequest.current) setHistoryLoading(false); }
  }, [authFetch]);
  useEffect(() => { if (ready && profile.isAdmin) void loadHistory(); }, [ready, profile.isAdmin, loadHistory]);

  const monthGroups = useMemo(() => {
    const months = items.reduce<Record<string, RequestItem[]>>((groups, item) => { (groups[periodKey(item)] ??= []).push(item); return groups; }, {});
    return Object.entries(months).sort(([a], [b]) => b.localeCompare(a));
  }, [items]);
  const historyGroups = useMemo(() => {
    const groups = historyItems.reduce<Record<string, FinalHistoryItem[]>>((result, item) => {
      (result[finalPeriodKey(item)] ??= []).push(item);
      return result;
    }, {});
    return Object.entries(groups).sort(([a], [b]) => b.localeCompare(a));
  }, [historyItems]);
  const monthKeys = useMemo(() => activeTab === "history" ? historyPeriods : monthGroups.map(([month]) => month), [activeTab, historyPeriods, monthGroups]);
  const availableYears = useMemo(() => Array.from(new Set(monthKeys.map((month) => month.split("/")[0]))).sort((a, b) => b.localeCompare(a)), [monthKeys]);
  const [selectedYear, setSelectedYear] = useState("");
  const [selectedMonth, setSelectedMonth] = useState("");
  const linkedRequestHandled = useRef(false);
  const availableMonths = useMemo(() => monthKeys.filter((month) => month.startsWith(`${selectedYear}/`)).map((month) => month.split("/")[1]), [monthKeys, selectedYear]);
  useEffect(() => {
    if (!availableYears.length) { setSelectedYear(""); setSelectedMonth(""); return; }
    if (!linkedRequestHandled.current && items.length) {
      linkedRequestHandled.current = true;
      const linkedId = Number(new URLSearchParams(window.location.search).get("request"));
      const linked = items.find((item) => item.id === linkedId);
      if (linked) {
        const [year, month] = periodKey(linked).split("/");
        setSelectedYear(year); setSelectedMonth(month);
        void toggleFlow(linked);
        return;
      }
    }
    const nextYear = availableYears.includes(selectedYear) ? selectedYear : availableYears[0];
    const yearMonths = monthKeys.filter((month) => month.startsWith(`${nextYear}/`)).map((month) => month.split("/")[1]);
    const nextMonth = yearMonths.includes(selectedMonth) ? selectedMonth : (yearMonths[0] ?? "");
    if (nextYear !== selectedYear) setSelectedYear(nextYear);
    if (nextMonth !== selectedMonth) setSelectedMonth(nextMonth);
  }, [availableYears, monthKeys, selectedMonth, selectedYear, items]);
  const selectedPeriod = selectedYear && selectedMonth ? `${selectedYear}/${selectedMonth}` : "";
  useDataRefresh(["requests", "clock"], async () => {
    await load(false, true);
    if (expandedId !== null) await loadFlow(expandedId, true);
  }, ready && profile.isAdmin);
  useDataRefresh(["history"], () => loadHistory(selectedPeriod || undefined, true), ready && profile.isAdmin);
  useEffect(() => {
    if (ready && profile.isAdmin && activeTab === "history" && selectedPeriod) void loadHistory(selectedPeriod);
  }, [ready, profile.isAdmin, activeTab, selectedPeriod, loadHistory]);
  const visibleMonthGroups = useMemo(() => monthGroups.filter(([month]) => month === selectedPeriod), [monthGroups, selectedPeriod]);
  const visibleHistoryGroups = useMemo(() => historyGroups.filter(([month]) => month === selectedPeriod), [historyGroups, selectedPeriod]);
  const visibleItems = useMemo(() => visibleMonthGroups.flatMap(([, monthItems]) => monthItems), [visibleMonthGroups]);
  useEffect(() => {
    const id = Number(new URLSearchParams(window.location.search).get("request"));
    if (!linkedRequestScrolled.current && visibleItems.some((item) => item.id === id)) {
      linkedRequestScrolled.current = true;
      document.getElementById(`request-${id}`)?.scrollIntoView({ block: "center" });
    }
  }, [visibleItems]);
  const currentItems = useMemo(() => {
    const teams = new Map<string, RequestItem>();
    for (const item of visibleItems) {
      if (!["approved", "completed"].includes(item.status)) continue;
      if ((teams.get(item.team_id)?.revision ?? 0) < item.revision) teams.set(item.team_id, item);
    }
    return [...teams.values()];
  }, [visibleItems]);
  const periodClosed = currentItems.some((item) => item.submission_closed);
  const historySaved = currentItems.length > 0 && currentItems.every((item) => item.status === "completed");
  const selectedChannel = mattermost.channels.find(channel => channel.id === channelId);
  const mattermostSent = Boolean(selectedChannel) && currentItems.length > 0 && currentItems.every((item) => item.mattermost_sent_channels?.[channelId]);

  async function toggleFlow(item: RequestItem) {
    if (expandedId === item.id) { setExpandedId(null); return; }
    setExpandedId(item.id);
    await loadFlow(item.id);
  }
  async function loadFlow(id: number, background = false) {
    const requestId = ++flowRequest.current;
    if (!background) setFlowLoading(id);
    try { const response = await authFetch(`/api/requests/${id}/events`, { cache: "no-store", signal: AbortSignal.timeout(15_000) }); if (!response.ok) throw await getError(response, "دریافت روند درخواست انجام نشد."); const result = await response.json() as { request: RequestItem }; if (requestId === flowRequest.current) setFlow((current) => ({ ...current, [id]: result.request.events ?? [] })); }
    catch (error) { if (background) throw error; setMessage(failedMessage(error)); } finally { if (requestId === flowRequest.current) setFlowLoading(null); }
  }

  async function review(id: number, status: "approved" | "rejected") {
    if (status === "rejected") { setRejection({ id, reason: "" }); return; }
    setApprovalId(id);
  }
  async function submitApproval() {
    if (approvalId === null || approvalSubmitting) return;
    setApprovalSubmitting(true);
    try {
      const response = await authFetch(`/api/requests/${approvalId}/review`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "approved", explanation: "" }) });
      if (!response.ok) throw await getError(response, "بررسی درخواست انجام نشد.");
      setApprovalId(null); await load(false);
    } catch (error) { setMessage(failedMessage(error)); } finally { setApprovalSubmitting(false); }
  }
  async function submitRejection() {
    if (!rejection?.reason.trim() || rejectionSubmitting) return; setRejectionSubmitting(true);
    try { const response = await authFetch(`/api/requests/${rejection.id}/review`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status: "rejected", explanation: rejection.reason.trim() }) }); if (!response.ok) throw await getError(response, "بررسی درخواست انجام نشد."); setRejection(null); await load(false); }
    catch (error) { setMessage(failedMessage(error)); } finally { setRejectionSubmitting(false); }
  }
  async function downloadRequest(item: RequestItem) {
    try { const response = await authFetch(item.download_url, { cache: "no-store" }); if (!response.ok) throw await getError(response, "دانلود فایل درخواست انجام نشد."); const url = URL.createObjectURL(await response.blob()); const link = document.createElement("a"); link.href = url; link.download = item.xlsx_filename; link.click(); setTimeout(() => URL.revokeObjectURL(url), 0); }
    catch (error) { setMessage(failedMessage(error)); }
  }
  async function downloadHistory(item: FinalHistoryItem, format: "xlsx" | "pdf") {
    const path = format === "pdf" ? item.pdf_download_url : item.xlsx_download_url;
    try {
      const response = await authFetch(path, { cache: "no-store" });
      if (!response.ok) throw await getError(response, "دانلود فایل سابقه انجام نشد.");
      const url = URL.createObjectURL(await response.blob()); const link = document.createElement("a");
      link.href = url; link.download = format === "xlsx" ? item.xlsx_filename : item.pdf_filename; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (error) { setMessage(failedMessage(error)); }
  }
  async function deleteHistory(item: FinalHistoryItem) {
    try {
      const response = await authFetch(`/api/final-exports/${item.id}`, { method: "DELETE" });
      if (!response.ok) throw await getError(response, "حذف سابقه انجام نشد.");
      setHistoryItems((current) => current.filter((history) => history.id !== item.id));
      await Promise.all([loadHistory(selectedPeriod), load(false)]);
      setMessage({ text: "سابقه حذف شد؛ تاریخچه تیم‌ها و گزارش‌ها به‌روز شدند." });
    } catch (error) { setMessage(failedMessage(error)); }
  }
  const closeConfirmation = useCallback(() => { if (!confirmationBusy) setConfirmation(null); }, [confirmationBusy]);
  async function runConfirmation() {
    if (!confirmation || confirmationBusy) return;
    setConfirmationBusy(true);
    try { await confirmation.action(); setConfirmation(null); }
    finally { setConfirmationBusy(false); }
  }
  async function createFiles() {
    if (creatingFiles) return;
    const approved = currentItems; if (!approved.length) { setMessage({ text: "درخواست تأییدشده‌ای برای این ماه وجود ندارد.", isError: true }); return; }
    setCreatingFiles(true);
    try {
      const response = await authFetch("/api/requests/export", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ request_ids: approved.map((item) => item.id) }) });
      if (!response.ok) throw await getError(response, "ساخت خروجی انجام نشد.");
      const result = await response.json() as { xlsx: string; pdf: string; xlsx_filename: string; pdf_filename: string; request_ids: number[] }; saveHex(result.xlsx, result.xlsx_filename, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"); saveHex(result.pdf, result.pdf_filename, "application/pdf");
      setMessage({ text: "فایل‌های آخرین نسخه‌های تأییدشده دانلود شدند." });
    } catch (error) { setMessage(failedMessage(error)); }
    finally { setCreatingFiles(false); }
  }
  async function sendToMattermost() {
    if (!currentItems.length || !selectedChannel || periodClosed || mattermostSending) return;
    setMattermostSending(true);
    try {
      const response = await authFetch("/api/mattermost/send", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ request_ids: currentItems.map((item) => item.id), channel_id: channelId }) });
      if (!response.ok) throw await getError(response, "ارسال به Mattermost انجام نشد.");
      const result = await response.json() as { request_ids: number[]; mattermost_sent_at: string; channel_id: string; channel_name: string };
      setItems((current) => current.map((item) => result.request_ids.includes(item.id) ? { ...item, mattermost_sent_at: result.mattermost_sent_at, mattermost_sent_channels: { ...item.mattermost_sent_channels, [result.channel_id]: result.mattermost_sent_at } } : item));
      setMessage({ text: `فایل نهایی به کانال ${result.channel_name} در Mattermost ارسال شد.` });
    } catch (error) { setMessage(failedMessage(error)); } finally { setMattermostSending(false); }
  }
  async function finalizeExport() {
    if (!currentItems.length || periodClosed || finalizingExport) return;
    setFinalizingExport(true);
    try {
      const finalize = await authFetch("/api/requests/finalize", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ request_ids: currentItems.map((item) => item.id) }) });
      if (!finalize.ok) throw await getError(finalize, "ثبت تاریخچه انجام نشد.");
      const result = await finalize.json() as { request_ids: number[] };
      setItems((current) => current.map((item) => result.request_ids.includes(item.id) ? { ...item, status: "completed" } : item));
      setMessage({ text: "آخرین نسخه‌های تأییدشده در تاریخچه ثبت شدند." }); await Promise.all([load(false), loadHistory()]);
    } catch (error) { setMessage(failedMessage(error)); } finally { setFinalizingExport(false); }
  }

  function renderMonthFilter(label: string) {
    return <div className="admin-month-filter"><label><span>سال</span><select value={selectedYear} onChange={(event) => { setSelectedYear(event.target.value); setSelectedMonth(""); }} disabled={creatingFiles || finalizingExport || mattermostSending || !availableYears.length} aria-label={`انتخاب سال ${label}`}>{availableYears.map((year) => <option key={year} value={year}>{faNumber.format(Number(year))}</option>)}</select></label><label><span>ماه</span><select value={selectedMonth} onChange={(event) => setSelectedMonth(event.target.value)} disabled={creatingFiles || finalizingExport || mattermostSending || !availableMonths.length} aria-label={`انتخاب ماه ${label}`}>{availableMonths.map((month) => <option key={month} value={month}>{reportingMonthLabel(Number(selectedYear), Number(month))}</option>)}</select></label></div>;
  }

  function renderRequest(item: RequestItem) {
    const events = flow[item.id] ?? [];
    const roles = Object.keys(item.counts);
    return <article id={`request-${item.id}`} className={`admin-request-card ${item.status}`} key={item.id} role="button" tabIndex={0} aria-expanded={expandedId === item.id} onClick={() => void toggleFlow(item)} onKeyDown={(event) => { if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); void toggleFlow(item); } }}>
      <div className="admin-request-heading"><div><strong>نسخه {faNumber.format(item.revision)} · {faNumber.format(item.count)} روز · {item.start}</strong><small>{item.requester_name}{item.requester_email ? ` · ${item.requester_email}` : ""}</small><small className={`request-source-badge ${item.source}`}>{item.source === "excel" ? "ارسال با فایل اکسل" : "ساخته‌شده در سایت"}</small><small className="admin-request-time"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.5" /><path d="M12 7v5l3 2" /></svg><span>ساعت {formatClock(item.created_at)}</span></small></div><span className={`request-status ${item.status}`}>{statusLabel(item.status)}</span></div>
      {item.team_id === "monitoring" ? <div className="admin-counts admin-monitoring-counts">{(["m", "n"] as const).map((shift) => <span className={shift === "m" ? "morning" : "night"} key={shift}><b>{shift === "m" ? "شیفت صبح" : "شیفت شب"}</b>{monitoringCounts(item.counts, shift)}</span>)}</div> : <div className="admin-counts">{roles.map((role) => <span key={role}><b>{role === "onsite" ? "حضور" : role.toUpperCase()}</b> {Object.entries(item.counts[role] ?? {}).map(([name, count]) => `${name.trim()} (${faNumber.format(count)})`).join(" · ")}</span>)}</div>}
      {item.review_note && <p className={`request-note ${item.status}`}>{item.review_note}</p>}
      <div className="admin-request-actions"><a className="history-download" href={item.download_url} onClick={(event) => { event.preventDefault(); event.stopPropagation(); void downloadRequest(item); }}>دانلود Excel</a>{item.status === "pending" && (item.submission_closed ? <span className="request-lock">مهلت این ماه پایان یافته است</span> : <><button className="request-approve" type="button" onClick={(event) => { event.stopPropagation(); void review(item.id, "approved"); }}>تأیید درخواست</button><button className="request-reject" type="button" onClick={(event) => { event.stopPropagation(); void review(item.id, "rejected"); }}>رد با توضیح</button></>)}</div>
      {expandedId === item.id && <div className="request-flow" onClick={(event) => event.stopPropagation()}><div className="request-flow-heading"><strong>روند درخواست</strong><span>{flowLoading === item.id ? "در حال دریافت…" : `${faNumber.format(events.length)} رویداد`}</span></div>{flowLoading === item.id ? <div className="request-flow-loading"><span className="loading-spinner" />در حال دریافت روند…</div> : events.length === 0 ? <p className="request-flow-empty">رویدادی ثبت نشده است.</p> : <div className="request-timeline">{events.map((event) => <div className="request-event" key={event.id}><span className={`request-event-dot ${event.type}`} /><div><strong>{eventLabel(event.type)}</strong><small>{event.actor_name} · {new Date(event.created_at).toLocaleString("fa-IR")}</small>{event.note && <p>{event.note}</p>}</div></div>)}</div>}</div>}
    </article>;
  }

  function renderHistory(item: FinalHistoryItem) {
    return <article className="admin-final-history-card" key={item.id}>
      <div className="admin-final-history-heading"><div><strong>خروجی نهایی ماه {periodMonth(finalPeriodKey(item))}</strong><small>{item.title} · تیم‌های تأییدشده · فایل کامل</small></div><span>نسخه {faNumber.format(item.revision)}</span></div>
      <div className="admin-final-history-meta"><span>{faNumber.format(item.count)} روز</span><time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString("fa-IR")}</time></div>
      <div className="admin-final-history-actions"><button className="history-download" type="button" onClick={() => void downloadHistory(item, "xlsx")}>{item.xlsx_placeholder ? "دانلود اکسل موقت" : "دانلود اکسل نهایی"}</button><button className="history-download" type="button" onClick={() => void downloadHistory(item, "pdf")}>دانلود PDF نهایی</button><button className="history-delete" type="button" onClick={() => setConfirmation({ title: "حذف خروجی نهایی", description: `نسخه ${faNumber.format(item.revision)} تاریخچه ماه ${periodMonth(finalPeriodKey(item))} حذف می‌شود و تاریخچه تیم‌ها و گزارش‌ها بر اساس نسخه‌های باقی‌مانده به‌روز می‌شوند. درخواست‌های اصلی باقی می‌مانند.`, confirmLabel: "حذف سابقه", action: () => deleteHistory(item) })}>حذف سابقه</button></div>
    </article>;
  }

  if (!ready) return <main className="auth-loading"><div className="auth-loading-card"><span className="loading-spinner" /><strong>در حال اتصال امن…</strong></div></main>;
  if (!profile.isAdmin) return <main className="admin-shell"><section className="admin-empty"><h1>دسترسی محدود است</h1><p>این بخش فقط برای مدیران سامانه است.</p><Link href="/">بازگشت به برنامه</Link></section></main>;
  return <main className="admin-shell">
    <AdminHeader />
    {message && <div className={`admin-message${message.isError ? " error" : ""}`} role={message.isError ? "alert" : "status"}>{message.text}</div>}
    <AdminNavigation active={activeTab} onSelect={setActiveTab} />
    {activeTab === "requests" ? <>
      <div className="admin-toolbar"><div className="admin-toolbar-info"><strong>{faNumber.format(visibleItems.length)} درخواست</strong><span>فقط درخواست‌های ماه انتخاب‌شده نمایش داده می‌شود.</span></div>{renderMonthFilter("درخواست‌ها")}<button className="primary-button" type="button" onClick={() => void createFiles()} aria-busy={creatingFiles} disabled={creatingFiles || finalizingExport || mattermostSending || loading || !currentItems.length}>{creatingFiles ? "در حال ساخت فایل‌ها…" : "ساخت Excel و PDF تأییدشده‌های این ماه"}</button></div>
      {currentItems.length > 0 && <section className="export-followup" aria-live="polite">
        <div><strong>آخرین نسخه تأییدشده {faNumber.format(currentItems.length)} تیم · {periodMonth(selectedPeriod)}</strong>
          <p>{periodClosed ? "مهلت این ماه پایان یافته است؛ مشاهده و دانلود سوابق امکان‌پذیر است." : "هر اصلاح تأییدشده، در نسخه بعدی تاریخچه همراه سایر تیم‌ها ثبت می‌شود."}</p>
          <p>{historySaved ? "✓ ثبت‌شده در تاریخچه" : "آماده ثبت در تاریخچه"}{selectedChannel && <> · {mattermostSent ? "✓ ارسال‌شده به کانال" : "هنوز ارسال نشده به کانال"} <bdi dir="ltr">{selectedChannel.name}</bdi></>}</p>
          {!selectedChannel && <p>{mattermost.error || "کانالی برای Mattermost تنظیم نشده است."}</p>}
        </div>
        <div className="export-followup-actions">
          <button className="primary-button" type="button" disabled={periodClosed || finalizingExport || mattermostSending || creatingFiles} onClick={() => void finalizeExport()}>{finalizingExport ? "در حال ثبت…" : "ثبت در تاریخچه"}</button>
          <div className="mattermost-controls" role="group" aria-label="ارسال به Mattermost">
            <select className="secondary-button mattermost-channel" aria-label="کانال Mattermost" dir="ltr" value={channelId} disabled={!mattermost.channels.length || periodClosed || finalizingExport || mattermostSending || creatingFiles} onChange={event => setChannelId(event.target.value)}>
              {!mattermost.channels.length && <option value="">—</option>}
              {mattermost.channels.map(channel => <option key={channel.id} value={channel.id}>{channel.name}</option>)}
            </select>
            <button className="secondary-button" type="button" disabled={!selectedChannel || periodClosed || finalizingExport || mattermostSending || creatingFiles} onClick={() => void sendToMattermost()}>{mattermostSending ? "در حال ارسال…" : mattermostSent ? "ارسال دوباره به Mattermost" : "ارسال به Mattermost"}</button>
          </div>
        </div>
      </section>}
      {loading ? <div className="admin-empty"><span className="loading-spinner" />در حال دریافت درخواست‌ها…</div> : monthGroups.length === 0 ? <div className="admin-empty">درخواستی برای بررسی وجود ندارد.</div> : visibleMonthGroups.length === 0 ? <div className="admin-empty">برای این ماه درخواستی وجود ندارد.</div> : <div className="admin-month-list">{visibleMonthGroups.map(([month, monthItems]) => { const teams = Object.entries(monthItems.reduce<Record<string, RequestItem[]>>((groups, item) => { (groups[item.team_name] ??= []).push(item); return groups; }, {})); return <section className="admin-month-group" key={month}><div className="admin-month-heading"><div><span className="step-label">ماه گزارش</span><h2>ماه {periodMonth(month)}</h2></div><span>{faNumber.format(monthItems.length)} درخواست</span></div><div className="admin-team-grid">{teams.map(([team, teamItems]) => <section className="admin-team-card" key={team}><div className="admin-team-heading"><h3>{team === "زیرساخت" ? "زیرساخت OS" : team}</h3><span>{faNumber.format(teamItems.length)} درخواست</span></div>{teamItems.map(renderRequest)}</section>)}</div></section>; })}</div>}
    </> : <section className="admin-final-history-view" aria-labelledby="admin-history-title"><div className="admin-final-history-view-heading"><div><span className="step-label">خروجی‌های نهایی</span><h2 id="admin-history-title">تاریخچه آنکال</h2></div><span>{faNumber.format(visibleHistoryGroups.reduce((total, [, values]) => total + values.length, 0))} نسخه</span>{renderMonthFilter("تاریخچه")}</div>{historyLoading ? <div className="admin-empty"><span className="loading-spinner" />در حال دریافت تاریخچه…</div> : historyGroups.length === 0 ? <div className="admin-empty">هنوز خروجی نهایی‌ای ثبت نشده است.</div> : <div className="admin-final-history-month-list">{visibleHistoryGroups.map(([month, monthItems]) => <section className="admin-final-history-month" key={month}><div className="admin-month-heading"><div><span className="step-label">ماه گزارش</span><h3>ماه {periodMonth(month)}</h3></div><span>{faNumber.format(monthItems.length)} خروجی</span></div><div className="admin-final-history-list">{monthItems.map(renderHistory)}</div></section>)}</div>}</section>}
    {approvalId !== null && <div className="rejection-modal-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !approvalSubmitting) setApprovalId(null); }}><section className="rejection-modal approval-modal" role="dialog" aria-modal="true" aria-labelledby="approval-title"><div className="rejection-modal-header"><div><span className="approval-kicker">بررسی درخواست</span><h2 id="approval-title">تأیید درخواست</h2></div><button className="rejection-close" type="button" aria-label="بستن" disabled={approvalSubmitting} onClick={() => setApprovalId(null)}>×</button></div><p>این نسخه جایگزین نسخه تأییدشده قبلی این تیم می‌شود. نسخه‌های قبلی در سوابق باقی می‌مانند. آیا تأیید می‌کنید؟</p><div className="rejection-modal-actions"><button className="rejection-cancel" type="button" disabled={approvalSubmitting} onClick={() => setApprovalId(null)}>انصراف</button><button className="approval-confirm" type="button" disabled={approvalSubmitting} onClick={() => void submitApproval()}>{approvalSubmitting ? "در حال ثبت…" : "تأیید درخواست"}</button></div></section></div>}
    {rejection && <div className="rejection-modal-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !rejectionSubmitting) setRejection(null); }}><section className="rejection-modal" role="dialog" aria-modal="true" aria-labelledby="rejection-title"><div className="rejection-modal-header"><div><span className="rejection-kicker">بررسی درخواست</span><h2 id="rejection-title">رد درخواست</h2></div><button className="rejection-close" type="button" aria-label="بستن" disabled={rejectionSubmitting} onClick={() => setRejection(null)}>×</button></div><p>دلیل رد این درخواست را برای تیم درخواست‌کننده بنویسید.</p><textarea data-dialog-autofocus value={rejection.reason} placeholder="دلیل رد درخواست را وارد کنید..." onChange={(event) => setRejection({ ...rejection, reason: event.target.value })} disabled={rejectionSubmitting} /><div className="rejection-modal-actions"><button className="rejection-cancel" type="button" disabled={rejectionSubmitting} onClick={() => setRejection(null)}>انصراف</button><button className="rejection-confirm" type="button" disabled={!rejection.reason.trim() || rejectionSubmitting} onClick={() => void submitRejection()}>{rejectionSubmitting ? "در حال ثبت…" : "رد درخواست"}</button></div></section></div>}
    {confirmation && <ConfirmDialog title={confirmation.title} description={confirmation.description} confirmLabel={confirmation.confirmLabel} busy={confirmationBusy} onCancel={closeConfirmation} onConfirm={() => void runConfirmation()} />}
  </main>;
}
