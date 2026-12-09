export function normalizePersonName(value: string, aliases: Record<string, string> = {}): string {
  const name = value.normalize("NFKC").replace(/[يى]/g, "ی").replace(/ك/g, "ک").replace(/\u200c/g, " ")
    .replace(/[\u200b\u200d\u200e\u200f\ufeff\u202a-\u202e\u2066-\u2069]/g, "").replace(/\s+/g, " ").trim();
  return aliases[name] ?? name;
}
