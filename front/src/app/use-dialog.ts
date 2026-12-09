"use client";

import { useEffect, useRef } from "react";

const focusableSelector = 'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])';

export function useDialog(selector: string | null, onClose: () => void) {
  const closeRef = useRef(onClose);
  const returnFocus = useRef<HTMLElement | null>(null);
  useEffect(() => { closeRef.current = onClose; }, [onClose]);

  useEffect(() => {
    if (!selector) return;
    const dialog = document.querySelector<HTMLElement>(selector);
    if (!dialog) return;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (!returnFocus.current?.isConnected) returnFocus.current = previousFocus;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const focusable = () => Array.from(dialog.querySelectorAll<HTMLElement>(focusableSelector))
      .filter((element) => element.checkVisibility() && element.tabIndex >= 0);
    if (!dialog.contains(document.activeElement)) {
      const initial = dialog.querySelector<HTMLElement>('[data-dialog-autofocus="true"]') ?? focusable()[0];
      initial?.focus({ preventScroll: true });
    }

    function handleKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        closeRef.current();
      }
      if (event.key !== "Tab") return;
      const controls = focusable();
      const first = controls[0], last = controls[controls.length - 1];
      if (!first) { event.preventDefault(); return; }
      if (!dialog!.contains(document.activeElement) || (event.shiftKey && document.activeElement === first)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener("keydown", handleKey, true);
    return () => {
      document.removeEventListener("keydown", handleKey, true);
      document.body.style.overflow = previousOverflow;
      const remaining = Array.from(document.querySelectorAll<HTMLElement>('[role="dialog"]')).filter((element) => element !== dialog);
      if (!remaining.length) {
        if (returnFocus.current?.isConnected) returnFocus.current.focus({ preventScroll: true });
        returnFocus.current = null;
      } else if (previousFocus?.isConnected && remaining.some((element) => element.contains(previousFocus))) {
        previousFocus.focus({ preventScroll: true });
      }
    };
  }, [selector]);
}
