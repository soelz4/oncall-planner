import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import "./globals.css";
import { AuthProvider } from "./auth-provider";


export const metadata: Metadata = {
  title: "برنامه‌ریز آنکال",
  description: "برنامه‌ریزی شیفت‌های آنکال تیم‌ها و بررسی درخواست‌های ماهانه",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#f3e9df",
};

const themeScript = `
(() => {
  let saved = null;
  try { saved = localStorage.getItem("oncall-theme"); } catch (_) {}
  const system = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  document.documentElement.dataset.theme = saved === "light" || saved === "dark" ? saved : system;
})();`;

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="fa" dir="rtl" data-theme="light" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
