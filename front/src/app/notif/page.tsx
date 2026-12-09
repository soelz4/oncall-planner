"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth-provider";
import styles from "./notif.module.css";

type Attempt = { id?: number; status: string; kind: string; history_revision: number; created_at: string; http_status: number | null; detail: string; start_date: string | null };
type Person = { email: string; name: string; team: string; logs: Attempt[]; latest: Attempt | null; can_test: boolean; planner_only: boolean };
type Dashboard = { people: Person[]; teams: Record<string, string>; total: number; sent: number; failed: number; live: boolean; reminder_time: string; run: { started_at: string; exit_code: number | null } | null };
const statuses: Record<string, string> = { sent: "ارسال شد", failed: "ناموفق", pending: "در حال بررسی", recovered: "ارسال تأیید شد" };
const kinds: Record<string, string> = { scheduled: "یادآوری", test: "آزمایش", update: "به‌روزرسانی برنامه" };
const number = (value: number) => value.toLocaleString("fa-IR");
const stamp = (value: string) => new Date(value).toLocaleString("fa-IR", { timeZone: "Asia/Tehran", dateStyle: "medium", timeStyle: "short" });

function Icon({ name }: { name: "send" | "users" | "check" | "alert" | "clock" | "chevron" | "refresh" }) {
  const paths = {
    send: "m22 2-7 20-4-9-9-4 20-7ZM22 2 11 13", users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M16 3a4 4 0 0 1 0 8M22 21v-2a4 4 0 0 0-3-3.87M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z",
    check: "m5 12 4 4L19 6", alert: "M12 8v5M12 17h.01M10.3 3.9 1.8 18.1A2 2 0 0 0 3.5 21h17a2 2 0 0 0 1.7-2.9L13.7 3.9a2 2 0 0 0-3.4 0Z",
    clock: "M12 8v4l3 2M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z", chevron: "m14 6-6 6 6 6", refresh: "M20 7a9 9 0 1 0 1 9M20 3v5h-5",
  };
  return <svg className="icon" viewBox="0 0 24 24" aria-hidden="true"><path d={paths[name]} /></svg>;
}

function Badge({ attempt }: { attempt: Attempt | null }) {
  return <span className={`badge ${attempt?.status ?? "neutral"}`}>{attempt && <Icon name={attempt.status === "failed" ? "alert" : attempt.status === "pending" ? "clock" : "check"} />}{attempt ? statuses[attempt.status] ?? attempt.status : "هنوز ارسالی ندارد"}</span>;
}

function kind(attempt: Attempt) {
  return `${kinds[attempt.kind] ?? attempt.kind}${attempt.history_revision ? ` · نسخهٔ ${number(attempt.history_revision)}` : ""}`;
}

export default function NotificationCenter() {
  const { ready, profile, authFetch } = useAuth();
  const [data, setData] = useState<Dashboard | null>(null);
  const [team, setTeam] = useState("");
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState<{ message: string; error: boolean } | null>(null);
  const [sending, setSending] = useState("");
  const busy = useRef(false);
  const refresh = useRef<() => Promise<void>>(async () => {});
  const avatars = useRef(new Map<string, string>());
  const [animals] = useState(() => {
    const pool = Array.from({ length: 100 }, (_, index) => String(index + 1).padStart(3, "0"));
    for (let count = pool.length; count > 1; count--) {
      const index = Math.floor(Math.random() * count);
      [pool[count - 1], pool[index]] = [pool[index], pool[count - 1]];
    }
    return pool;
  });
  function avatar(person: Person) {
    const key = person.email || person.name;
    if (!avatars.current.has(key)) avatars.current.set(key, animals[avatars.current.size % animals.length]);
    return `/notif/avatars/${avatars.current.get(key)}.svg`;
  }

  useEffect(() => {
    if (!ready || !profile.isAdmin) return;
    const controller = new AbortController();
    let fetching = false;
    setData(null);
    async function load() {
      if (fetching || busy.current || document.hidden) return;
      fetching = true;
      try {
        const response = await authFetch(`/api/notif${team ? `?team=${encodeURIComponent(team)}` : ""}`, { cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]) });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "دریافت وضعیت انجام نشد؛ دوباره به‌صورت خودکار تلاش می‌شود.");
        if (controller.signal.aborted) return;
        setData(current => JSON.stringify(current) === JSON.stringify(result) ? current : result);
        setError("");
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "دریافت وضعیت انجام نشد.");
      } finally { fetching = false; }
    }
    refresh.current = load;
    void load();
    const timer = window.setInterval(load, 5000);
    const visible = () => { if (!document.hidden) void load(); };
    window.addEventListener("focus", visible);
    document.addEventListener("visibilitychange", visible);
    return () => { controller.abort(); window.clearInterval(timer); window.removeEventListener("focus", visible); document.removeEventListener("visibilitychange", visible); };
  }, [ready, profile.isAdmin, authFetch, team]);

  async function sendTest(email: string) {
    if (busy.current) return;
    busy.current = true;
    setSending(email);
    try {
      const response = await authFetch("/api/notif/test", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email }) });
      const result = await response.json();
      setFeedback({ message: result.message || result.detail || "ارسال انجام نشد.", error: !response.ok });
    } catch {
      setFeedback({ message: "نتیجهٔ ارسال دریافت نشد؛ سوابق را پیش از آزمایش دوباره بررسی کنید.", error: true });
    } finally { busy.current = false; setSending(""); await refresh.current(); }
  }

  if (!ready) return null;
  if (!profile.isAdmin) return <main className="auth-loading"><div><strong>این بخش فقط برای مدیر سامانه در دسترس است.</strong><p><Link href="/">بازگشت به برنامه</Link></p></div></main>;

  return <div className={styles.root}>
    <header className="topbar"><Link className="brand" href="/admin"><span className="brand-mark small"><Icon name="send" /></span><span>آنکال <span className="brand-divider">/</span> اعلان‌ها</span></Link><Link className="back-link" href="/admin">بازگشت به پنل مدیریت</Link></header>
    <main className="page">
      <section className="intro"><div><p className="eyebrow">NOTIFICATION CENTER</p><h1>هر اعلان، در زمان درست</h1><p className="muted">همکاران و وضعیت پیام‌های خصوصی آن‌ها را یک‌جا ببینید.</p></div><div className="schedule-note"><Icon name="clock" /><span>یادآوری روز بعد از ساعت <b dir="ltr">{data?.reminder_time ?? "11:00"}</b><small>به وقت تهران · بررسی هر ۱۵ دقیقه</small></span></div></section>
      {error && <div className="notice error" role="alert">{error}</div>}
      {feedback && <div className={`notice ${feedback.error ? "error" : ""}`} role="status">{feedback.message}</div>}
      {!data ? <p className="muted" role="status">{error ? "تلاش دوباره هر ۵ ثانیه انجام می‌شود." : "در حال دریافت وضعیت…"}</p> : <>
        <section className="stats" aria-label="خلاصه وضعیت">
          {([{ label: "همکاران", value: number(data.total), icon: "users", color: "purple" }, { label: "آخرین ارسال موفق", value: number(data.sent), icon: "check", color: "green" }, { label: "نیاز به بررسی", value: number(data.failed), icon: "alert", color: "orange" }, { label: "ارسال خودکار", value: data.live ? "فعال" : "پیش‌نمایش", icon: "clock", color: "purple" }] as const).map(stat => <div className="stat" key={stat.label}><span className={`stat-icon ${stat.color}`}><Icon name={stat.icon} /></span><div><span className="muted">{stat.label}</span><strong className={stat.label === "ارسال خودکار" ? "mode-title" : undefined}>{stat.value}</strong></div></div>)}
        </section>
        <section className="list-card">
          <div className="list-toolbar"><div><h2>همکاران و ارسال‌ها</h2><p className="muted">{data.live ? "پیام‌های آزمایشی در سوابق مشخص شده‌اند." : "ارسال خودکار غیرفعال است؛ دکمهٔ آزمایش پیام واقعی می‌فرستد."}</p></div><div className="filter"><select aria-label="فیلتر تیم" value={team} onChange={event => setTeam(event.target.value)}><option value="">همهٔ تیم‌ها</option>{Object.entries(data.teams).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></div></div>
          {Object.entries(data.teams).map(([id, name]) => {
            const members = data.people.filter(person => person.team === id);
            if (!members.length) return null;
            return <section key={id} className="team-section" aria-label={name}><div className="team-heading"><h3>{name}</h3><span className="count">{number(members.length)} همکار</span></div>{members.map(person => <article className="person" key={`${person.team}:${person.email || person.name}`}>
              <div className="person-row"><div className="identity"><img className="avatar" src={avatar(person)} width="40" height="40" alt="" loading="lazy" decoding="async" /><div><h4>{person.name || "بدون نام"}{person.planner_only && <span className="role">برنامه‌ریز</span>}</h4><span className="email" dir="ltr">{person.email || "ایمیل ثبت نشده"}</span></div></div><div className="delivery-status"><Badge attempt={person.latest} /><span className="detail">{person.latest ? `${kind(person.latest)} · ${stamp(person.latest.created_at)}` : "پس از اولین ارسال، وضعیت نمایش داده می‌شود."}</span></div><button className="test-button" disabled={!person.can_test || Boolean(sending)} onClick={() => void sendTest(person.email)} title="ارسال یک پیام آزمایشی خصوصی"><Icon name="send" />{sending === person.email ? "در حال ارسال…" : "آزمایش ارسال"}</button></div>
              <details className="logs"><summary><Icon name="chevron" />سوابق ارسال{person.logs.length > 0 && <span className="log-count">{number(person.logs.length)}</span>}</summary><div className="log-list">{person.logs.length ? person.logs.map((log, index) => <div className="log-entry" key={log.id ?? index}><Badge attempt={log} /><span>{kind(log)}</span><time>{stamp(log.created_at)}</time><code>{log.http_status ? `HTTP ${log.http_status}` : log.status === "failed" ? "بدون پاسخ HTTP" : "—"}</code>{log.detail && <p dir="auto">{log.detail}</p>}</div>) : <p className="empty-log">هنوز گزارشی از تلاش‌های ارسال ثبت نشده است.</p>}</div></details>
            </article>)}</section>;
          })}
          {!data.people.length && <div className="empty-state"><Icon name="users" /><h3>همکاری برای نمایش وجود ندارد</h3></div>}
          <div className="list-footer"><span className="refresh-status"><Icon name="refresh" />به‌روزرسانی خودکار هر ۵ ثانیه</span><span>{data.run ? `آخرین بررسی ${stamp(data.run.started_at)}${data.run.exit_code === null ? " · در حال بررسی" : data.run.exit_code !== 0 ? " · نیاز به بررسی" : ""}` : "در انتظار اولین بررسی خودکار"}</span></div>
        </section><p className="footnote">آزمایش ارسال، وضعیت یادآوری اصلی را تغییر نمی‌دهد. همکاران بدون ایمیل معتبر، اعلان دریافت نمی‌کنند.</p>
      </>}
    </main>
  </div>;
}
