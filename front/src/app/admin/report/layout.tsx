import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = { title: "گزارش آنکال · مدیریت سامانه" };

export default function ReportLayout({ children }: { children: ReactNode }) {
  return children;
}
