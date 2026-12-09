export type InboxItem = {
  id: string; event_id: number | null; reminder_day: string;
  title: string; body: string; href: string; created_at: string; unread: boolean; notify: boolean;
};
export type Inbox = { items: InboxItem[]; unread_count: number; latest_event_id: number; reminder_day: string; data_versions?: import("./data-updates").DataVersions };
type DeliveryState = { event: number; reminder: string };

export const browserPreferenceKey = (subject: string) => `oncall-browser-notifications:v1:${subject}`;

export function browserEnabled(subject: string): boolean {
  try { return localStorage.getItem(browserPreferenceKey(subject)) === "true"; } catch { return false; }
}

export function deliveryBatch(inbox: Inbox, previous: DeliveryState | null) {
  const items = inbox.items.filter((item) => item.unread && item.notify && (item.event_id === null
    ? item.reminder_day > (previous?.reminder ?? "")
    : previous !== null && item.event_id > previous.event));
  return {
    items,
    next: { event: Math.max(previous?.event ?? 0, inbox.latest_event_id), reminder: inbox.reminder_day > (previous?.reminder ?? "") ? inbox.reminder_day : previous?.reminder ?? "" },
  };
}

export async function deliverBrowserNotifications(subject: string, inbox: Inbox): Promise<void> {
  if (!browserEnabled(subject) || Notification.permission !== "granted") return;
  async function deliver() {
    // The lock and user-specific cursor prevent duplicate alerts across tabs/reloads.
    // If storage is unavailable, keep the inbox working without repeated OS alerts.
    const key = `oncall-notification-delivery:v1:${subject}`;
    let previous: DeliveryState | null;
    try {
      const raw = JSON.parse(localStorage.getItem(key) || "null");
      previous = raw && Number.isSafeInteger(raw.event) && typeof raw.reminder === "string" ? raw : null;
      localStorage.setItem(key, JSON.stringify(previous));
    } catch { return; }
    const { items, next } = deliveryBatch(inbox, previous);
    if (items.length) {
      const registration = await navigator.serviceWorker.register("/notifications-sw.js");
      const active = registration.active ? registration : await navigator.serviceWorker.ready;
      // Keep review explanations and names out of lock-screen previews.
      await active.showNotification(items.length === 1 ? items[0].title : `${new Intl.NumberFormat("fa-IR").format(items.length)} اعلان تازه`, {
        body: "برای مشاهده جزئیات، برنامه‌ریز آنکال را باز کنید.",
        icon: "/icon.png", tag: `oncall:${subject}`, dir: "rtl", lang: "fa",
        data: { href: items[0].href },
      });
    }
    try { localStorage.setItem(key, JSON.stringify(next)); } catch { /* Inbox remains available. */ }
  }
  if (navigator.locks) await navigator.locks.request(`oncall-notifications:${subject}`, { ifAvailable: true }, async (lock) => { if (lock) await deliver(); });
  else await deliver();
}
