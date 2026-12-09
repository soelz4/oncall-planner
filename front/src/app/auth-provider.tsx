"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { mutationTopics, publishDataChange } from "./data-updates";
import { useDataRefresh } from "./use-data-refresh";

type Profile = { subject: string; name: string; email: string; isAdmin: boolean; teams: string[]; adminTeams: string[] };
type AuthContextValue = { ready: boolean; authFetch: typeof fetch; logout: () => void; profile: Profile };
const emptyProfile: Profile = { subject: "", name: "", email: "", isAdmin: false, teams: [], adminTeams: [] };
const AuthContext = createContext<AuthContextValue>({ ready: false, authFetch: fetch, logout: () => undefined, profile: emptyProfile });
const unavailable = "ارتباط با سامانه ورود برقرار نشد. دوباره تلاش کنید.";

function sessionFetch(input: RequestInfo | URL, init: RequestInit = {}) {
  const method = (init.method ?? (input instanceof Request ? input.method : "GET")).toUpperCase();
  if (method === "GET" || method === "HEAD") return fetch(input, init);

  const headers = new Headers(init.headers ?? (input instanceof Request ? input.headers : undefined));
  const csrf = document.cookie.split("; ").find(cookie => cookie.startsWith("csrftoken="));
  if (csrf) headers.set("X-CSRFToken", csrf.slice("csrftoken=".length));
  return fetch(input, { ...init, headers });
}

async function fetchProfile(): Promise<Profile | null> {
  const response = await fetch("/api/profile", { cache: "no-store" });
  if (response.status === 401) return null;
  if (!response.ok) throw new Error("profile");
  const result = await response.json() as {
    subject: string; name: string; email: string; is_admin: boolean; teams: string[]; admin_teams: string[];
  };
  return {
    subject: result.subject,
    name: result.name,
    email: result.email,
    isAdmin: result.is_admin,
    teams: result.teams,
    adminTeams: result.admin_teams,
  };
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);
  const [initialized, setInitialized] = useState(false);
  const [authError, setAuthError] = useState("");
  const [pending, setPending] = useState(false);

  useEffect(() => {
    let active = true;
    async function initialize() {
      try {
        const response = await fetch("/api/auth/session", { cache: "no-store" });
        if (!response.ok) throw new Error("session");
        const session = await response.json() as { authenticated: boolean };
        const current = session.authenticated ? await fetchProfile() : null;
        if (active) {
          setProfile(current);
          setInitialized(true);
        }
      } catch {
        if (active) setAuthError(unavailable);
      } finally {
        if (active) setLoading(false);
      }
    }
    void initialize();
    return () => { active = false; };
  }, []);

  const authFetch = useCallback<typeof fetch>(async (input, init = {}) => {
    const response = await sessionFetch(input, init);
    if (response.status === 401) setProfile(null);
    if (response.ok && typeof input === "string") {
      const topics = mutationTopics(input, init.method ?? "GET");
      if (topics.some(topic => topic === "requests" || topic === "history" || topic === "members")) window.dispatchEvent(new Event("oncall:notifications-changed"));
      publishDataChange(topics, true);
    }
    return response;
  }, []);

  const ready = profile !== null;
  useDataRefresh(["members"], async () => {
    const next = await fetchProfile();
    setProfile(current => JSON.stringify(current) === JSON.stringify(next) ? current : next);
  }, ready);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    setPending(true);
    setAuthError("");
    try {
      const response = await sessionFetch("/api/auth/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: values.get("username"), password: values.get("password") }),
      });
      if (response.status === 401) {
        setAuthError("نام کاربری یا گذرواژه نادرست است.");
        return;
      }
      if (!response.ok) throw new Error("login");
      const loaded = await fetchProfile();
      if (!loaded) throw new Error("profile");
      form.reset();
      setProfile(loaded);
    } catch {
      setAuthError(unavailable);
    } finally {
      setPending(false);
    }
  }

  const logout = useCallback(async () => {
    try {
      const response = await sessionFetch("/api/auth/logout", { method: "POST" });
      if (!response.ok) throw new Error("logout");
      setAuthError("");
      setProfile(null);
    } catch {
      setAuthError(unavailable);
    }
  }, []);

  const value = useMemo(() => ({ ready, authFetch, logout, profile: profile ?? emptyProfile }), [ready, profile, authFetch, logout]);
  if (loading) return <main className="auth-loading"><div className="auth-loading-card"><span className="loading-spinner" /><strong>در حال بررسی ورود…</strong></div></main>;
  if (!initialized) return <main className="auth-loading"><div><strong>{authError}</strong><button className="retry-button" type="button" onClick={() => window.location.reload()}>تلاش دوباره</button></div></main>;
  if (!ready) return (
    <main className="auth-loading">
      <form className="auth-loading-card auth-login" onSubmit={submit}>
        <h1>ورود به برنامه‌ریز آنکال</h1>
        <label>نام کاربری<input name="username" autoComplete="username" dir="ltr" required /></label>
        <label>گذرواژه<input name="password" type="password" autoComplete="current-password" dir="ltr" required /></label>
        {authError && <p role="alert">{authError}</p>}
        <button type="submit" disabled={pending}>{pending ? "در حال ورود…" : "ورود"}</button>
      </form>
    </main>
  );
  return <AuthContext.Provider value={value}>{authError && <p className="auth-error" role="alert">{authError}</p>}{children}</AuthContext.Provider>;
}

export const useAuth = () => useContext(AuthContext);
