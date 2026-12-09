"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "./auth-provider";
import { sortReportRows, type ReportSort, type SortColumn } from "./report-sort";
import { useDataRefresh } from "./use-data-refresh";
import { AdminHeader, AdminNavigation } from "./admin/admin-chrome";

type Counts = { total: number; holiday: number; l1: number; l2: number; morning: number; night: number };
type Point = Counts & { has_history: boolean };
type Entity = { name: string; totals: Counts; series: Point[] };
type Group = Entity & { id: string; people: Entity[] };
type Team = Group & { schema?: { kind: "layers" | "monitoring"; assignment_roles: { id: string; label: string }[] }; groups?: Group[] };
type Period = { key: string; label: string };
type Report = Entity & { periods: Period[]; history_months: number; teams: Team[] };
const faNumber = new Intl.NumberFormat("fa-IR", { useGrouping: false });
const faDate = (value: string) => value.replace(/\d/g, (digit) => "۰۱۲۳۴۵۶۷۸۹"[Number(digit)]);
const normalizeSearch = (value: string) => value.replace(/ي/g, "ی").replace(/ك/g, "ک").replace(/\s+/g, " ").trim().toLowerCase();

function TrendChart({ periods, series }: { periods: Period[]; series: Point[] }) {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(780);
  const [hovered, setHovered] = useState<number | null>(null);
  useEffect(() => {
    if (!frame.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(240, Math.round(entry.contentRect.width))));
    observer.observe(frame.current);
    return () => observer.disconnect();
  }, []);
  const maximum = Math.max(4, Math.ceil(Math.max(...series.map((point) => point.total)) / 4) * 4);
  const x = (index: number) => periods.length === 1 ? width / 2 : 58 + index * (width - 84) / (periods.length - 1);
  const y = (value: number) => 212 - value * 184 / maximum;
  const selected = Math.min(hovered ?? periods.length - 1, periods.length - 1);
  function line(metric: "total" | "holiday") {
    let length = 0;
    let distance = 0;
    const distances: (number | null)[] = [];
    const path = series.map((point, index) => {
      const connected = point.has_history && index > 0 && series[index - 1].has_history;
      if (connected) {
        const segment = Math.hypot(x(index) - x(index - 1), y(point[metric]) - y(series[index - 1][metric]));
        length += segment;
        distance += segment;
      } else distance = 0;
      // SVG dashes restart at each gap; isolated points never receive a pulse.
      distances.push(point.has_history && (connected || series[index + 1]?.has_history) ? distance : null);
      return point.has_history ? `${connected ? "L" : "M"}${x(index)},${y(point[metric])}` : "";
    }).join(" ");
    // The pulse head travels 108 units per cycle on a normalized 100-unit path.
    return { path, phases: distances.map((value) => value === null || !length ? null : value / length * 100 / 108), hasLine: length > 0 };
  }
  const lines = { total: line("total"), holiday: line("holiday") };
  return <figure className="report-chart">
    <div className="report-chart-scroll" ref={frame}>
      <svg viewBox={`0 0 ${width} 258`} role="group" aria-label="نمودار خطی تعداد شیفت‌ها و شیفت‌های تعطیل به تفکیک ماه">
        {[0, 1, 2, 3, 4].map((tick) => <g key={tick}><line x1="58" x2={width - 26} y1={y(tick * maximum / 4)} y2={y(tick * maximum / 4)} className="report-grid-line" /><text x="40" y={y(tick * maximum / 4) + 4} textAnchor="end" className="report-axis-label">{faNumber.format(tick * maximum / 4)}</text></g>)}
        {(["total", "holiday"] as const).map((metric) => {
          const { path, hasLine } = lines[metric];
          return <g key={metric}>
            <path d={path} className={`report-trend-${metric}`} />
            {hasLine && <path d={path} pathLength={100} className={`report-trend-${metric} report-trend-pulse`} aria-hidden="true" />}
          </g>;
        })}
        {periods.map((period, index) => <g key={period.key}>
          {(index % Math.ceil(periods.length / Math.max(2, Math.floor(width / 120))) === 0 || index === periods.length - 1) && <text x={x(index)} y="245" textAnchor="middle" className="report-axis-label">{faDate(period.key)}</text>}
          {series[index].has_history && <>
            {(["holiday", "total"] as const).map((metric) => {
              const phase = lines[metric].phases[index];
              return <circle key={metric} cx={x(index)} cy={y(series[index][metric])} r={metric === "holiday" ? 3 : selected === index ? 6 : 4}
                className={`report-dot-${metric}${phase === null ? "" : " report-node-active"}`}
                style={phase === null ? undefined : { animationDelay: `calc(var(--report-flow-duration) * ${phase})` }} />;
            })}
            <circle cx={x(index)} cy={y(series[index].total)} r="15" className="report-chart-hit" tabIndex={0} role="button" aria-label={`${period.label}: ${faNumber.format(series[index].total)} شیفت، ${faNumber.format(series[index].holiday)} شیفت تعطیل`} onPointerEnter={() => setHovered(index)} onPointerLeave={() => setHovered(null)} onFocus={() => setHovered(index)} onBlur={() => setHovered(null)} onClick={() => setHovered(index)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setHovered(index); } }} />
          </>}
        </g>)}
      </svg>
    </div>
    <figcaption className="report-chart-readout" aria-live="polite"><strong>{periods[selected].label}</strong>{series[selected].has_history ? <span>{faNumber.format(series[selected].total)} شیفت <i>·</i> {faNumber.format(series[selected].holiday)} شیفت تعطیل</span> : <span>برای این ماه سابقه‌ای ثبت نشده است.</span>}</figcaption>
  </figure>;
}

export default function ReportDashboard({ teamId: requestedTeamId }: { teamId?: string }) {
  const { ready, profile, authFetch } = useAuth();
  const [data, setData] = useState<Report | null>(null);
  const [months, setMonths] = useState(6);
  const [teamId, setTeamId] = useState("");
  const [personName, setPersonName] = useState("");
  const [groupId, setGroupId] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<ReportSort>({ column: "total", direction: "desc" });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const isTeamReport = requestedTeamId !== undefined;
  const canView = isTeamReport ? profile.isAdmin || profile.teams.includes(requestedTeamId) : profile.isAdmin;
  const pendingReport = useRef<AbortController | null>(null);
  const loadReport = useCallback(async (background = false) => {
    if (!ready || !canView) return;
    pendingReport.current?.abort();
    const controller = new AbortController();
    pendingReport.current = controller;
    if (!background) { setLoading(true); setError(""); setData(null); }
    try {
      const path = isTeamReport ? `/api/teams/${encodeURIComponent(requestedTeamId)}/report` : "/api/reports/oncall";
      const response = await authFetch(`${path}?months=${months}`, { cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]) });
      if (!response.ok) {
        let detail = "دریافت گزارش انجام نشد. دوباره تلاش کنید.";
        try { detail = (await response.json()).detail || detail; } catch {}
        throw new Error(detail);
      }
      const report = await response.json() as Report;
      if (!controller.signal.aborted) { setData(report); setError(""); }
    } catch (failure) {
      if (controller.signal.aborted) return;
      if (background) throw failure;
      setError(failure instanceof Error ? failure.message : "دریافت گزارش انجام نشد.");
    } finally { if (pendingReport.current === controller) setLoading(false); }
  }, [ready, canView, isTeamReport, requestedTeamId, authFetch, months]);
  useEffect(() => {
    void loadReport();
    return () => pendingReport.current?.abort();
  }, [loadReport, refresh]);
  useDataRefresh(["history", "members"], () => loadReport(true), ready && canView);

  const team = data?.teams.find((value) => value.id === (requestedTeamId ?? teamId));
  const group = team?.groups?.find((value) => value.id === groupId);
  const people = group?.people ?? team?.people;
  const person = people?.find((value) => value.name === personName);
  const scope = person ?? group ?? team ?? (isTeamReport ? null : data);
  const isMonitoring = team?.schema?.kind === "monitoring" || team?.id === "monitoring";
  const parallelLayers = !isMonitoring && (team?.schema?.assignment_roles.length ?? (team?.id === "infra" || team?.id === "db" ? 2 : 1)) > 1;
  const extraMetrics: { key: "morning" | "night" | "l1" | "l2"; label: string }[] = isMonitoring
    ? [{ key: "morning", label: "شیفت صبح" }, { key: "night", label: "شیفت شب" }]
    : parallelLayers ? [{ key: "l1", label: "L1" }, { key: "l2", label: "L2" }] : [];
  const historyMonths = scope?.series.filter((point) => point.has_history).length ?? 0;
  const peopleCount = person ? 1 : people ? people.length : data?.teams.reduce((sum, value) => sum + value.people.length, 0) ?? 0;
  const rows = useMemo(() => sortReportRows((people ?? data?.teams ?? []).filter((value) => normalizeSearch(value.name).includes(normalizeSearch(search))), sort), [people, data, search, sort]);
  function heading(column: SortColumn, label: string) {
    const active = sort.column === column;
    return <th scope="col" key={column} aria-sort={active ? sort.direction === "asc" ? "ascending" : "descending" : "none"}><button className="report-sort" type="button" onClick={() => setSort(current => ({ column, direction: current.column === column && current.direction === "asc" ? "desc" : "asc" }))}>{label}<span aria-hidden="true">{active ? sort.direction === "asc" ? "▴" : "▾" : "↕"}</span></button></th>;
  }
  function selectTeam(id: string) { setSort({ column: "total", direction: "desc" }); setTeamId(id); setGroupId(""); setPersonName(""); setSearch(""); }
  function selectGroup(id: string) { setSort({ column: "total", direction: "desc" }); setGroupId(id); setPersonName(""); setSearch(""); }

  if (!ready) return <main className="auth-loading"><span className="loading-spinner" /></main>;
  if (!canView) return <main className="admin-shell"><section className="admin-empty"><h1>دسترسی محدود است</h1><p>{isTeamReport ? "گزارش هر تیم فقط برای اعضای همان تیم در دسترس است." : "گزارش‌ها فقط برای مدیران سامانه در دسترس هستند."}</p><Link href="/">بازگشت به برنامه</Link></section></main>;
  return <main className="admin-shell report-shell">
    <AdminHeader report teamReport={isTeamReport ? team?.name ?? "تیم" : undefined} />{!isTeamReport && <AdminNavigation active="report" />}
    <section className={`report-filters${team?.groups?.length ? " has-groups" : ""}`} aria-label="فیلترهای گزارش">
      <label><span>بازه گزارش</span><select aria-label="بازه گزارش" value={months} onChange={(event) => setMonths(Number(event.target.value))}>{[3, 6, 12, 24].map((value) => <option key={value} value={value}>{faNumber.format(value)} ماه اخیر تاریخچه</option>)}</select></label>
      <label><span>تیم</span>{isTeamReport ? <span className="report-team-value">{team?.name ?? "در حال دریافت…"}</span> : <select aria-label="تیم" value={teamId} onChange={(event) => selectTeam(event.target.value)} disabled={!data}><option value="">همه تیم‌ها</option>{data?.teams.map((value) => <option key={value.id} value={value.id}>{value.name}</option>)}</select>}</label>
      {!!team?.groups?.length && <label><span>گروه</span><select aria-label="گروه" value={group?.id ?? ""} onChange={(event) => selectGroup(event.target.value)}><option value="">همه گروه‌ها</option>{team.groups.map((value) => <option key={value.id} value={value.id}>{value.name}</option>)}</select></label>}
      <label><span>همکار</span><select aria-label="همکار" value={person?.name ?? ""} onChange={(event) => setPersonName(event.target.value)} disabled={!team}><option value="">همه اعضای {group ? "گروه" : "تیم"}</option>{people?.map((value) => <option key={value.name} value={value.name}>{value.name}</option>)}</select></label>
      <button className="secondary-button report-refresh" type="button" disabled={loading} onClick={() => setRefresh((value) => value + 1)} aria-label="به‌روزرسانی گزارش" title="به‌روزرسانی گزارش"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 11a8 8 0 0 0-14.6-4.5L3 10M3 5v5h5M4 13a8 8 0 0 0 14.6 4.5L21 14M21 19v-5h-5" /></svg></button>
    </section>
    <div className="report-content" aria-busy={loading}>
      {loading ? <div className="admin-empty" role="status"><span className="loading-spinner" />در حال دریافت گزارش…</div> : error ? <div className="admin-message error" role="alert">{error}<button className="secondary-button" type="button" onClick={() => setRefresh((value) => value + 1)}>تلاش دوباره</button></div> : data && scope && (data.periods.length ? <>
        <section className="report-metrics" aria-label="خلاصه گزارش">
          {[["کل شیفت‌ها", scope.totals.total, "total"], ["شیفت‌های تعطیل", scope.totals.holiday, "holiday"], ["شیفت‌های عادی", scope.totals.total - scope.totals.holiday, "regular"], [person ? "ماه‌های دارای سابقه" : "همکاران", person ? historyMonths : peopleCount, "people"]].map(([label, value, tone]) => <article className={`report-metric ${tone}`} key={tone}><span>{label}</span><strong>{faNumber.format(Number(value))}</strong><small>{scope.name}</small></article>)}
        </section>
        <section className="report-card" aria-labelledby="report-trend-title">
          <div className="report-card-heading"><div><p className="step-label">{person ? `${team?.name} · ${person.name}` : scope.name}</p><h2 id="report-trend-title">روند ماهانه شیفت‌ها</h2></div><div className="report-chart-legend"><span><i className="total" />کل شیفت‌ها</span><span><i className="holiday" />شیفت‌های تعطیل</span></div></div>
          {!!extraMetrics.length && <div className="report-breakdown">{extraMetrics.map(({key, label}) => <span key={key}><b>{label}</b>{faNumber.format(scope.totals[key])}</span>)}</div>}
          <TrendChart key={`${requestedTeamId ?? teamId}/${groupId}/${personName}/${months}`} periods={data.periods} series={scope.series} />
        </section>
        <section className="report-card" aria-labelledby="report-table-title">
          <div className="report-card-heading"><div><p className="step-label">{group?.name ?? team?.name ?? "نمای کلی"}</p><h2 id="report-table-title">{team ? "گزارش همکاران" : "گزارش تیم‌ها"}</h2></div><input className="report-search" type="search" aria-label={team ? "جست‌وجوی همکار" : "جست‌وجوی تیم"} placeholder={team ? "جست‌وجوی همکار…" : "جست‌وجوی تیم…"} value={search} onChange={(event) => setSearch(event.target.value)} /></div>
          <div className="report-table-scroll"><table className="report-table"><thead><tr>{heading("name", team ? "همکار" : "تیم")}{heading("total", "کل شیفت‌ها")}{heading("regular", "عادی")}{heading("holiday", "تعطیل")}{extraMetrics.map(({key, label}) => heading(key, label))}{!team && heading("people", "همکاران")}</tr></thead><tbody>
            {rows.map((row) => <tr key={row.name} className={person?.name === row.name ? "selected" : ""}><th scope="row"><button type="button" onClick={() => team ? setPersonName(personName === row.name ? "" : row.name) : selectTeam((row as Team).id)} aria-pressed={team ? person?.name === row.name : undefined}>{row.name}<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="m15 6-6 6 6 6" /></svg></button></th><td><strong>{faNumber.format(row.totals.total)}</strong></td><td>{faNumber.format(row.totals.total - row.totals.holiday)}</td><td>{faNumber.format(row.totals.holiday)}</td>{extraMetrics.map(({key}) => <td key={key}>{faNumber.format(row.totals[key])}</td>)}{!team && <td>{faNumber.format((row as Team).people.length)}</td>}</tr>)}
            {!rows.length && <tr><td colSpan={(team ? 4 : 5) + extraMetrics.length}>نتیجه‌ای پیدا نشد.</td></tr>}
          </tbody></table></div>
          <p className="report-table-hint">برای نمایش نمودار {team ? "هر همکار، نام او" : "هر تیم و همکاران آن، نام تیم"} را انتخاب کنید.</p>
        </section>
        <p className="report-source">منبع: آخرین نسخه تاریخچه ثبت‌شده در {faNumber.format(historyMonths)} ماه از این بازه؛ درخواست‌ها و پیش‌نویس‌ها محاسبه نمی‌شوند. {!team ? "هر انتخاب L1/L2 یا صبح/شب یک شیفت مستقل است." : isMonitoring ? "هر انتخاب صبح یا شب یک شیفت مستقل است." : parallelLayers ? "هر انتخاب L1 یا L2 یک شیفت مستقل است." : "هر روز آنکال یک شیفت محسوب می‌شود."} تعطیلات مطابق سابقه ذخیره‌شده هستند؛ ماه‌های بدون سابقه، نقطه‌ای در نمودار ندارند.</p>
      </> : <section className="admin-empty"><h2>هنوز سابقه‌ای ثبت نشده است.</h2><p>پس از ثبت برنامه در تاریخچه، گزارش تیم‌ها و همکاران اینجا نمایش داده می‌شود.</p><Link href={isTeamReport ? "/" : "/admin?tab=history"}>{isTeamReport ? "بازگشت به برنامه" : "مشاهده تاریخچه"}</Link></section>)}
    </div>
  </main>;
}
