"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useAuth } from "./auth-provider";
import { browserEnabled, browserPreferenceKey, deliverBrowserNotifications, type Inbox } from "./browser-notifications";
import { useDialog } from "./use-dialog";
import { changedTopics, dataCheckEvent, publishDataChange } from "./data-updates";

export default function NotificationBell() {
  const { ready, profile } = useAuth();
  if (!ready) return null;
  return <InboxBell key={`${profile.subject}:${profile.isAdmin}:${profile.adminTeams.join(",")}`} />;
}

function InboxBell() {
  const { authFetch, profile } = useAuth();
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [browserError, setBrowserError] = useState("");
  const [reading, setReading] = useState(false);
  const [enabling, setEnabling] = useState(false);
  const [supported, setSupported] = useState(false);
  const [enabled, setEnabled] = useState(false);
  const [permission, setPermission] = useState<NotificationPermission>("default");
  const active = useRef(false);
  const pending = useRef<AbortController | null>(null);
  const latest = useRef<Inbox | null>(null);
  useDialog(open ? '[aria-labelledby="notifications-title"]' : null, () => setOpen(false));

  const refresh = useCallback(async () => {
    if (!active.current || pending.current || !navigator.onLine) return;
    const controller = new AbortController();
    pending.current = controller;
    try {
      const response = await authFetch("/api/notifications", { cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]) });
      if (!response.ok) throw new Error("notifications");
      const result = await response.json() as Inbox;
      if (controller.signal.aborted || !active.current) return;
      if (result.data_versions) publishDataChange(changedTopics(latest.current?.data_versions ?? null, result.data_versions));
      latest.current = result;
      window.dispatchEvent(new Event(dataCheckEvent));
      setInbox(result); setError("");
      if (window.isSecureContext && "Notification" in window && "serviceWorker" in navigator) {
        void deliverBrowserNotifications(profile.subject, result).catch(() => {
          if (active.current) setBrowserError("نمایش اعلان مرورگر انجام نشد؛ اعلان‌ها در این فهرست در دسترس‌اند.");
        });
      }
    } catch {
      if (!controller.signal.aborted && active.current) setError("اعلان‌ها به‌روز نشدند. دوباره تلاش کنید.");
    } finally { if (pending.current === controller) pending.current = null; }
  }, [authFetch, profile.subject]);

  useEffect(() => {
    active.current = true;
    function syncPreference() {
      const available = window.isSecureContext && "Notification" in window && "serviceWorker" in navigator;
      setSupported(available);
      setPermission(available ? Notification.permission : "default");
      setEnabled(browserEnabled(profile.subject));
    }
    function wake() { syncPreference(); void refresh(); }
    function storageChanged(event: StorageEvent) {
      if (event.key === browserPreferenceKey(profile.subject)) syncPreference();
    }
    syncPreference(); void refresh();
    const timer = window.setInterval(() => {
      if (!document.hidden || ("Notification" in window && Notification.permission === "granted" && browserEnabled(profile.subject))) void refresh();
    }, 30_000);
    const visible = () => { if (!document.hidden) wake(); };
    document.addEventListener("visibilitychange", visible);
    window.addEventListener("focus", wake);
    window.addEventListener("online", wake);
    window.addEventListener("storage", storageChanged);
    window.addEventListener("oncall:notifications-changed", wake);
    return () => {
      active.current = false; pending.current?.abort(); pending.current = null;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", visible);
      window.removeEventListener("focus", wake);
      window.removeEventListener("online", wake);
      window.removeEventListener("storage", storageChanged);
      window.removeEventListener("oncall:notifications-changed", wake);
    };
  }, [profile.subject, refresh]);

  async function markRead() {
    if (!inbox || reading) return;
    setReading(true);
    try {
      const response = await authFetch("/api/notifications", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ through_event_id: inbox.latest_event_id, reminder_day: inbox.reminder_day }),
      });
      if (!response.ok) throw new Error("read");
      pending.current?.abort(); pending.current = null;
      await refresh();
    } catch { setError("ثبت خواندن اعلان‌ها انجام نشد. دوباره تلاش کنید."); }
    finally { setReading(false); }
  }

  async function toggleBrowser() {
    setBrowserError("");
    if (enabled && permission === "granted") {
      try { localStorage.setItem(browserPreferenceKey(profile.subject), "false"); setEnabled(false); }
      catch { setBrowserError("ذخیره تنظیمات مرورگر انجام نشد."); }
      return;
    }
    setEnabling(true);
    try {
      // Permission is requested only from this explicit button click.
      const result = Notification.permission === "default" ? await Notification.requestPermission() : Notification.permission;
      setPermission(result);
      if (result === "granted") {
        localStorage.setItem(browserPreferenceKey(profile.subject), "true"); setEnabled(true);
        if (latest.current) await deliverBrowserNotifications(profile.subject, latest.current);
      }
    } catch { setBrowserError("فعال‌سازی اعلان مرورگر انجام نشد. تنظیمات مرورگر را بررسی کنید."); }
    finally { setEnabling(false); }
  }

  const unread = inbox?.unread_count ?? 0;
  return <>
    <button className="notification-bell" type="button" aria-label={unread ? `اعلان‌ها، ${unread} خوانده‌نشده` : "اعلان‌ها"} title="اعلان‌ها" aria-haspopup="dialog" aria-expanded={open} onClick={() => { setOpen(true); void refresh(); }}>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" /></svg>
      {unread > 0 && <span className="notification-count" aria-hidden="true">{unread > 99 ? "۹۹+" : new Intl.NumberFormat("fa-IR").format(unread)}</span>}
    </button>
    {open && createPortal(<div className="drawer-layer notification-layer" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setOpen(false); }}>
      <aside className="history-drawer notification-drawer" role="dialog" aria-modal="true" aria-labelledby="notifications-title">
        <div className="drawer-header"><div><p className="step-label">رویدادهای ۳۰ روز اخیر</p><h2 id="notifications-title">اعلان‌ها</h2></div><button type="button" aria-label="بستن اعلان‌ها" onClick={() => setOpen(false)}>×</button></div>
        <div className="notification-controls">
          <button className="secondary-button" type="button" disabled={!unread || reading} onClick={() => void markRead()}>{reading ? "در حال ثبت…" : "همه خوانده شدند"}</button>
          {supported && permission !== "denied" && <button className="secondary-button" type="button" disabled={enabling} onClick={() => void toggleBrowser()}>{enabling ? "در حال فعال‌سازی…" : enabled && permission === "granted" ? "خاموش کردن اعلان مرورگر" : "فعال‌سازی اعلان مرورگر"}</button>}
          <p>{!supported ? "اعلان مرورگر در این مرورگر در دسترس نیست." : permission === "denied" ? "اعلان مرورگر مسدود است؛ از تنظیمات سایت در مرورگر اجازه دهید." : enabled && permission === "granted" ? "اعلان مرورگر روشن است؛ یک تب سامانه باید باز بماند." : "اعلان مرورگر خاموش است. برای دریافت اعلان، آن را فعال کنید."}</p>
          {browserError && <p role="status">{browserError}</p>}
        </div>
        {error && <div className="notification-error" role="status"><span>{error}</span><button type="button" onClick={() => void refresh()}>تلاش دوباره</button></div>}
        <div className="history-list notification-list">
          {!inbox ? (!error && <p className="drawer-empty">در حال دریافت اعلان‌ها…</p>) : !inbox.items.length ? <p className="drawer-empty">اعلان تازه‌ای ندارید.</p> : inbox.items.map((item) => <a className={`notification-item${item.unread ? " unread" : ""}`} href={item.href} key={item.id}>
            <strong>{item.title}{item.unread && <span className="notification-unread">خوانده‌نشده</span>}</strong><p>{item.body}</p><time dateTime={item.created_at}>{new Date(item.created_at).toLocaleString("fa-IR", { timeZone: "Asia/Tehran", dateStyle: "medium", timeStyle: "short" })}</time>
          </a>)}
          {inbox && inbox.items.length >= 50 && <p className="notification-footnote">۵۰ رویداد آخر نمایش داده می‌شود؛ سوابق کامل در درخواست‌ها باقی می‌ماند.</p>}
        </div>
      </aside>
    </div>, document.body)}
  </>;
}
