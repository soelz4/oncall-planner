type MemberIdentity = { firstName: string; lastName: string; email: string };

export function ownMemberNames(members: Record<string, MemberIdentity[]>, email: string, normalize = (name: string) => name): Set<string> {
  const address = email.trim().toLowerCase();
  return new Set(address ? Object.values(members).flat()
    .filter(member => member.email.trim().toLowerCase() === address)
    .map(member => normalize(`${member.firstName} ${member.lastName}`.trim())).filter(Boolean) : []);
}

export function ownOncallDays(assignments: Record<string, string[]>, names: Set<string>, normalize = (name: string) => name): Set<number> {
  const days = new Set<number>();
  if (names.size) for (const values of Object.values(assignments)) {
    values.forEach((name, index) => {
      if (name && names.has(normalize(name))) days.add(index);
    });
  }
  return days;
}
