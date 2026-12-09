"use client";

import Link from "next/link";
import HoverLogo from "../hover-logo";
import ThemeToggle from "../theme-toggle";
import NotificationBell from "../notification-bell";
import ProfileMenu from "../profile-menu";
import { useAuth } from "../auth-provider";

function AdminSectionIcon({ section }: { section: "requests" | "history" | "report" }) {
  const paths = {
    requests: "M9 3h6v4H9zM9 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-3M8 12h8M8 16h5",
    history: "M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 7v5l3 2",
    report: "M4 4v16h16M7 15l4-5 4 3 5-7",
  };
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[section]} /></svg>;
}

export function AdminHeader({ report = false, teamReport }: { report?: boolean; teamReport?: string }) {
  const { profile } = useAuth();
  return <header className="admin-header">
    <div className="admin-header-brand"><HoverLogo /><div><Link className="admin-home-link" href="/"><p className="eyebrow">{teamReport ? "TEAM REPORT" : "ON-CALL ADMIN"}</p><h1>{teamReport ? `گزارش ${teamReport}` : report ? "گزارش آنکال" : "پنل مدیریت درخواست‌ها"}</h1></Link><p>{teamReport ? "شیفت‌ها و روند ماهانه همکاران؛ فقط برای اعضای همین تیم." : report ? "تصویری روشن از شیفت‌های تیم‌ها و همکاران، بر اساس تاریخچه ثبت‌شده." : "درخواست‌ها را به تفکیک ماه و تیم بررسی و خروجی نهایی را ایجاد کنید."}</p></div></div>
    <div className="admin-header-actions">
      {profile.isAdmin && <Link className="profile-trigger notification-center-link" href="/notif" aria-label="مرکز اعلان‌های خصوصی" title="مرکز اعلان‌های خصوصی"><img src="/icons/telegram.svg" width="42" height="42" alt="" /></Link>}
      <ProfileMenu />
      <Link className="history-button" href="/">بازگشت</Link>
      <NotificationBell /><ThemeToggle />
    </div>
  </header>;
}

export function AdminNavigation({ active, onSelect }: {
  active: "requests" | "history" | "report";
  onSelect?: (section: "requests" | "history") => void;
}) {
  return <nav className="admin-view-tabs" aria-label="بخش‌های مدیریت">
    {(["requests", "history"] as const).map((section) => onSelect
      ? <button key={section} className={active === section ? "active" : ""} type="button" aria-pressed={active === section} onClick={() => onSelect(section)}><AdminSectionIcon section={section} />{section === "requests" ? "درخواست‌ها" : "تاریخچه"}</button>
      : <Link key={section} href={section === "requests" ? "/admin" : "/admin?tab=history"}><AdminSectionIcon section={section} />{section === "requests" ? "درخواست‌ها" : "تاریخچه"}</Link>)}
    <Link className={active === "report" ? "active" : ""} href="/admin/report" aria-current={active === "report" ? "page" : undefined}>
      <AdminSectionIcon section="report" />گزارش
    </Link>
  </nav>;
}
