export type SortColumn = "name" | "total" | "regular" | "holiday" | "l1" | "l2" | "morning" | "night" | "people";
export type ReportSort = { column: SortColumn; direction: "asc" | "desc" };
type Row = { name: string; totals: Record<Exclude<SortColumn, "name" | "regular" | "people">, number>; people?: unknown[] };
const names = new Intl.Collator("fa", { numeric: true, sensitivity: "base" });
export function sortReportRows<T extends Row>(rows: T[], sort: ReportSort): T[] {
  const value = (row: T) => sort.column === "regular" ? row.totals.total - row.totals.holiday
    : sort.column === "people" ? row.people?.length ?? 0 : sort.column === "name" ? 0 : row.totals[sort.column];
  return [...rows].sort((a, b) => {
    const result = sort.column === "name" ? names.compare(a.name, b.name) : value(a) - value(b);
    return result ? result * (sort.direction === "asc" ? 1 : -1) : names.compare(a.name, b.name);
  });
}
