"""Canonical person names at application boundaries, without fuzzy matching."""

import unicodedata


NAME_ALIASES: dict[str, str] = {}
_TRANSLATION = str.maketrans({
    "ي": "ی", "ى": "ی", "ك": "ک", "\u200c": " ", "\u200d": None,
    "\u200b": None, "\ufeff": None, "\u200e": None, "\u200f": None,
    **{chr(code): None for code in (*range(0x202a, 0x202f), *range(0x2066, 0x206a))},
})


def normalized_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).translate(_TRANSLATION).split())


def canonical_name(value: str) -> str:
    name = normalized_text(value)
    return NAME_ALIASES.get(name, name)


def canonical_parts(first: str, last: str) -> tuple[str, str]:
    first, last = normalized_text(first), normalized_text(last)
    full = " ".join(part for part in (first, last) if part)
    canonical = canonical_name(full)
    if canonical != full:
        first, _, last = canonical.partition(" ")
    return first, last


def canonical_assignments(assignments: dict) -> dict:
    return {role: [canonical_name(name) for name in names] for role, names in assignments.items()}


def canonical_options(options: dict) -> dict:
    return {**options, "pairs": [
        {**rule, "first": canonical_name(rule["first"]), "second": canonical_name(rule["second"])}
        for rule in options.get("pairs", [])
    ]} if options else {}
