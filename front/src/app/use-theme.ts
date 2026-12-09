"use client";

import { useEffect, useState } from "react";

type Theme = "light" | "dark";

function updateBrowserColor() {
  document.querySelector('meta[name="theme-color"]')?.setAttribute(
    "content",
    getComputedStyle(document.documentElement).getPropertyValue("--color-background").trim(),
  );
}

export function useTheme() {
  const [theme, setTheme] = useState<Theme>("light");

  useEffect(() => {
    setTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light");
    updateBrowserColor();
  }, []);

  function toggleTheme() {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    setTheme(next);
    updateBrowserColor();
    try { localStorage.setItem("oncall-theme", next); } catch {}
  }

  return { theme, toggleTheme };
}
