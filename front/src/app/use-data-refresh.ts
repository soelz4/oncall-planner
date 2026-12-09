"use client";

import { useEffect, useEffectEvent } from "react";
import { dataCheckEvent, dataEvent, type DataTopic } from "./data-updates";

export function useDataRefresh(topics: DataTopic[], refresh: () => unknown | Promise<unknown>, enabled = true) {
  const latestRefresh = useEffectEvent(refresh);
  const topicKey = topics.join(",");
  useEffect(() => {
    if (!enabled) return;
    const subscribed = topicKey.split(",");
    let active = true, running = false, pending = false;
    async function run() {
      if (!active || running || !pending || document.hidden || !navigator.onLine) return;
      running = true; pending = false;
      try {
        // False means a form has unsaved edits; retry on a later heartbeat.
        if (await latestRefresh() === false) { pending = true; return; }
      } catch { pending = true; return; }
      finally { running = false; }
      if (pending) void run();
    }
    const wake = () => { pending = true; void run(); };
    const changed = (event: Event) => {
      const topics = (event as CustomEvent<unknown>).detail;
      if (Array.isArray(topics) && topics.some(topic => subscribed.includes(topic))) wake();
    };
    const stored = (event: StorageEvent) => {
      if (event.key === "oncall:history-changed" && subscribed.some(topic => topic === "requests" || topic === "history")) wake();
      if (event.key !== dataEvent || !event.newValue) return;
      try { changed(new CustomEvent(dataEvent, { detail: JSON.parse(event.newValue).topics })); } catch {}
    };
    const restored = (event: PageTransitionEvent) => { if (event.persisted) wake(); };
    const checked = () => { if (pending) void run(); };
    window.addEventListener(dataEvent, changed);
    window.addEventListener(dataCheckEvent, checked);
    window.addEventListener("storage", stored);
    window.addEventListener("focus", wake);
    window.addEventListener("online", wake);
    window.addEventListener("pageshow", restored);
    document.addEventListener("visibilitychange", wake);
    return () => {
      active = false;
      window.removeEventListener(dataEvent, changed);
      window.removeEventListener(dataCheckEvent, checked);
      window.removeEventListener("storage", stored);
      window.removeEventListener("focus", wake);
      window.removeEventListener("online", wake);
      window.removeEventListener("pageshow", restored);
      document.removeEventListener("visibilitychange", wake);
    };
  }, [topicKey, enabled]);
}
