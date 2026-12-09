"use client";

import { useState } from "react";
import Link from "next/link";

export default function HoverLogo() {
  const [playing, setPlaying] = useState(false);

  return (
    <Link
      className={`header-mark${playing ? " is-playing" : ""}`}
      href="/"
      aria-label="بازگشت به صفحه اصلی"
      onPointerEnter={() => setPlaying(true)}
      onPointerLeave={() => setPlaying(false)}
      onFocus={() => setPlaying(true)}
      onBlur={() => setPlaying(false)}
    >
      <span className="logo-frame">
        <img className="header-logo-static" src="/logo.png" alt="" width="50" height="50" />
        {playing && <img className="header-logo-motion" src="/clock.gif" alt="" width="50" height="50" />}
      </span>
    </Link>
  );
}
