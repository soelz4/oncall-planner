type DateParts = { year: number; month: number; day: number };
type DayRequest = DateParts & { team_id: string; member_name: string; kind?: string; deleted_at?: string | null };

// A planning month runs from the 16th through the following 15th.
function periodKey(date: DateParts): number {
  return date.year * 12 + date.month - (date.day < 16 ? 1 : 0);
}

export function dayRequestUsage(notes: DayRequest[], team: string, member: string, kind: string, date: DateParts, normalize = (name: string) => name): { used: number; includesDate: boolean } {
  const name = normalize(member);
  const dates = new Set(notes.filter(note => !note.deleted_at && note.team_id === team
    && (note.kind ?? "unavailable") === kind && periodKey(note) === periodKey(date)
    && normalize(note.member_name) === name)
    .map(note => `${note.year}/${note.month}/${note.day}`));
  return { used: dates.size, includesDate: dates.has(`${date.year}/${date.month}/${date.day}`) };
}
