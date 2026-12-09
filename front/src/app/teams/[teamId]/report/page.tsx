import ReportDashboard from "../../../report-dashboard";

export const metadata = { title: "گزارش تیم · برنامه‌ریز آنکال" };

export default async function TeamReportPage({ params }: { params: Promise<{ teamId: string }> }) {
  const { teamId } = await params;
  return <ReportDashboard key={teamId} teamId={teamId} />;
}
