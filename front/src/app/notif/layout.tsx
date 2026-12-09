import type { Metadata } from "next";

export const metadata: Metadata = { title: "مرکز اعلان‌های آنکال", icons: { icon: "/notif/favicon.png" } };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
