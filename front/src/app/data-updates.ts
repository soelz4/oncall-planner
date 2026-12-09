export const dataTopics = ["requests", "history", "members", "availability", "draft", "calendar", "clock"] as const;
export type DataTopic = typeof dataTopics[number];
export type DataVersions = Partial<Record<DataTopic, string>>;
export const dataEvent = "oncall:data-changed";
export const dataCheckEvent = "oncall:data-checked";

export function changedTopics(previous: DataVersions | null, next: DataVersions): DataTopic[] {
  return dataTopics.filter(topic => next[topic] !== undefined && previous?.[topic] !== next[topic]);
}

export function mutationTopics(path: string, method: string): DataTopic[] {
  path = path.split("?")[0];
  method = method.toUpperCase();
  if ((method === "POST" && path === "/api/requests/finalize") || (method === "DELETE" && /^\/api\/final-exports\/\d+(\/xlsx|\/pdf)?$/.test(path))) return ["requests", "history"];
  if (method === "POST" && /^\/api\/requests(\/upload)?$/.test(path)) return ["requests", "draft"];
  if ((method === "POST" && /^\/api\/(requests\/\d+\/review|mattermost\/send)$/.test(path)) || (method === "DELETE" && /^\/api\/requests\/\d+$/.test(path))) return ["requests"];
  if (method === "POST" && path === "/api/schedules") return ["history"];
  if ((method === "POST" && path === "/api/availability-notes") || (method === "DELETE" && /^\/api\/availability-notes\/\d+$/.test(path))) return ["availability"];
  if (method === "PUT" && /^\/api\/teams\/[^/]+\/members$/.test(path)) return ["members"];
  if (method === "PUT" && /^\/api\/teams\/[^/]+\/draft$/.test(path)) return ["draft"];
  if (method === "PUT" && path === "/api/calendar") return ["calendar"];
  return [];
}

export function publishDataChange(topics: DataTopic[], broadcast = false) {
  if (!topics.length) return;
  window.dispatchEvent(new CustomEvent(dataEvent, { detail: topics }));
  if (broadcast) {
    try { localStorage.setItem(dataEvent, JSON.stringify({ topics, nonce: `${Date.now()}-${Math.random()}` })); } catch {}
  }
}
