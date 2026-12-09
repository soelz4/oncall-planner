"use client";

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { useAuth } from "./auth-provider";

export default function ProfileMenu({ isTeamAdmin }: { isTeamAdmin?: boolean }) {
  const { profile, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const pinned = useRef(false);
  const id = useId();
  const canManageTeam = isTeamAdmin ?? profile.adminTeams.length > 0;
  const role = profile.isAdmin ? "مدیر سامانه" : canManageTeam ? "مدیر تیم" : "کاربر تیم";
  const close = useCallback(() => { pinned.current = false; setOpen(false); }, []);

  useLayoutEffect(() => {
    if (!open) return;
    function position() {
      const bounds = trigger.current?.getBoundingClientRect();
      if (!bounds) return;
      const width = Math.min(280, window.innerWidth - 24);
      const left = bounds.right - width;
      setOffset(Math.max(12, Math.min(left, window.innerWidth - width - 12)) - left);
    }
    position();
    window.addEventListener("resize", position);
    return () => window.removeEventListener("resize", position);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function outside(event: PointerEvent) {
      if (event.target instanceof Node && !root.current?.contains(event.target)) close();
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") { trigger.current?.focus(); close(); }
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open, close]);

  return <div className="profile-menu" ref={root}
    onPointerEnter={(event) => { if (event.pointerType === "mouse") setOpen(true); }}
    onPointerLeave={() => { if (!pinned.current && !root.current?.contains(document.activeElement)) close(); }}
    onFocus={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(true); }}
    onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) close(); }}>
    <button className="profile-trigger" type="button" ref={trigger} aria-label="حساب کاربری"
      aria-expanded={open} aria-controls={id} aria-haspopup="dialog"
      onClick={() => { if (pinned.current) close(); else { pinned.current = true; setOpen(true); } }}>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="3.5" /><path d="M5 21v-2a7 7 0 0 1 14 0v2" /></svg>
    </button>
    {open && <section className="profile-popover" id={id} role="dialog" aria-labelledby={`${id}-title`} style={{ transform: `translateX(${offset}px)` }}>
      <div className="profile-card">
        <div className="profile-details">
          <span className="profile-kicker">حساب کاربری</span>
          <strong id={`${id}-title`}>{profile.name || "کاربر"}</strong>
          {profile.email && <span className="profile-email" dir="ltr">{profile.email}</span>}
          <span className={`profile-role-badge${profile.isAdmin || canManageTeam ? " admin" : ""}`}>{role}</span>
        </div>
        <button className="profile-logout" type="button" onClick={() => { close(); logout(); }}>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M9 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4M9 12h12m-4-4 4 4-4 4" /></svg>
          خروج
        </button>
      </div>
    </section>}
  </div>;
}
