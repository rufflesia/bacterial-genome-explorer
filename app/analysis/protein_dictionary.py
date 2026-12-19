from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


CORE_PROTEIN_DICTIONARY: Dict[str, List[str]] = {
    "PspA": ["pspA", "pneumococcal surface protein A", "choline-binding protein PspA"],
    "PspC": ["pspC", "CbpA", "SpsA", "Hic", "choline binding protein A", "pneumococcal surface protein C"],
    "Ply": ["ply", "pneumolysin", "thiol-activated cytolysin"],
    "PsaA": ["psaA", "pneumococcal surface adhesin A", "manganese ABC transporter substrate-binding lipoprotein"],
    "LytA": ["lytA", "N-acetylmuramoyl-L-alanine amidase", "autolysin"],
    "NanA": ["nanA", "sialidase A", "neuraminidase A"],
    "rpoB": ["RpoB", "DNA-directed RNA polymerase subunit beta"],
    "rpoC": ["RpoC", "DNA-directed RNA polymerase subunit beta'"],
    "gyrA": ["GyrA", "DNA gyrase subunit A"],
    "gyrB": ["GyrB", "DNA gyrase subunit B"],
    "parC": ["ParC", "DNA topoisomerase IV subunit A"],
    "recA": ["RecA", "recombinase RecA"],
    "dnaK": ["DnaK", "Hsp70", "molecular chaperone DnaK"],
    "groEL": ["GroEL", "Hsp60", "chaperonin GroEL", "mopA"],
    "fusA": ["FusA", "elongation factor G", "EF-G"],
    "tuf": ["Tuf", "elongation factor Tu", "EF-Tu"],
    "ftsZ": ["FtsZ", "cell division protein FtsZ"],
    "atpD": ["AtpD", "F0F1 ATP synthase subunit beta"],
    "oprF": ["OprF", "outer membrane porin F"],
    "toxA": ["ToxA", "exotoxin A"],
    "lasB": ["LasB", "elastase LasB", "pseudolysin"],
    "mecA": ["MecA", "PBP2a", "penicillin-binding protein 2a"],
    "blaTEM": ["TEM", "beta-lactamase TEM"],
    "blaCTX-M": ["CTX-M", "extended-spectrum beta-lactamase CTX-M"],
    "vanA": ["VanA", "D-alanine--D-lactate ligase"],
    "tetM": ["TetM", "tetracycline resistance ribosomal protection protein"],
    "katG": ["KatG", "catalase-peroxidase"],
    "inhA": ["InhA", "enoyl-ACP reductase"],
    "ompA": ["OmpA", "outer membrane protein A"],
    "fimH": ["FimH", "type 1 fimbrial adhesin"],
    "hlyA": ["HlyA", "hemolysin A", "alpha-hemolysin"],
    "stx1": ["Stx1", "Shiga toxin 1"],
    "stx2": ["Stx2", "Shiga toxin 2"],
    "spa": ["Spa", "immunoglobulin G-binding protein A", "protein A"],
    "hla": ["Hla", "alpha-hemolysin", "alpha-toxin"],
    "sodA": ["SodA", "superoxide dismutase Mn"],
    "sodB": ["SodB", "superoxide dismutase Fe"],
    "dnaA": ["DnaA", "chromosomal replication initiator protein DnaA"],
    "polA": ["PolA", "DNA polymerase I"],
    "mutS": ["MutS", "DNA mismatch repair protein MutS"],
    "clpP": ["ClpP", "ATP-dependent Clp protease proteolytic subunit"],
    "gapA": ["GapA", "glyceraldehyde-3-phosphate dehydrogenase"],
    "eno": ["Eno", "phosphopyruvate hydratase", "enolase"],
    "secY": ["SecY", "preprotein translocase subunit SecY"],
    "rpsL": ["RpsL", "30S ribosomal protein S12"],
}


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


@dataclass
class ProteinSuggestion:
    original_token: str
    suggested_name: Optional[str] = None
    ghost_hint: str = ""
    can_tab_accept: bool = False
    is_typo_or_case: bool = False
    shared_aliases: List[str] = field(default_factory=list)
    alternatives: List[str] = field(default_factory=list)


class ProteinDictionary:
    """Fast, deterministic 2-tier protein & gene suggestion dictionary:
    Tier 1: Curated canonical gene/protein symbols + short project gene symbols (<= 16 chars, single token)
    Tier 2: Multi-word protein descriptions (only matched on prefix/word-prefix for inputs >= 4 chars)."""

    def __init__(self, extra_terms: Optional[List[str]] = None) -> None:
        self.canonical_to_aliases: Dict[str, List[str]] = {
            k: list(v) for k, v in CORE_PROTEIN_DICTIONARY.items()
        }
        self._lookup_lower: Dict[str, str] = {}
        self._tier1_symbols: List[str] = []     # clean short symbols (e.g. PspA, PspC, rpoB, CbpA)
        self._tier2_phrases: List[str] = []     # multi-word protein names
        self._rebuild_index(extra_terms or [])

    def update_project_terms(self, terms: List[str]) -> None:
        self._rebuild_index(terms)

    def _rebuild_index(self, extra_terms: List[str]) -> None:
        self._lookup_lower.clear()
        tier1_map: Dict[str, str] = {}
        tier2_map: Dict[str, str] = {}

        for canon, aliases in self.canonical_to_aliases.items():
            self._lookup_lower[canon.lower()] = canon
            tier1_map[canon.lower()] = canon
            for al in aliases:
                low = al.lower()
                self._lookup_lower[low] = canon
                if " " not in al and len(al) <= 16:
                    tier1_map.setdefault(low, al)
                else:
                    tier2_map.setdefault(low, al)

        for term in extra_terms:
            t = (term or "").strip()
            if not t or len(t) < 2 or len(t) > 64:
                continue
            low = t.lower()
            if "hypothetical" in low or "uncharacterized" in low or "duf" in low:
                continue
            if low not in self._lookup_lower:
                self._lookup_lower[low] = t
            if " " not in t and len(t) <= 16 and re.match(r"^[A-Za-z][A-Za-z0-9_-]+$", t):
                tier1_map.setdefault(low, t)
            elif len(t) >= 5:
                tier2_map.setdefault(low, t)

        # Stable deterministic ordering (curated symbols first, then alphabetical)
        curated_low = {k.lower() for k in self.canonical_to_aliases}
        self._tier1_symbols = sorted(
            tier1_map.values(),
            key=lambda s: (0 if s.lower() in curated_low else 1, len(s), s.lower()),
        )
        self._tier2_phrases = sorted(tier2_map.values(), key=lambda s: (len(s), s.lower()))

    def get_synonyms(self, name: str) -> List[str]:
        canon = self._lookup_lower.get(name.strip().lower())
        if not canon:
            return []
        aliases = self.canonical_to_aliases.get(canon, [])
        return [a for a in ([canon] + aliases) if a.lower() != name.strip().lower()]

    def is_known_protein(self, token: str) -> bool:
        return token.strip().lower() in self._lookup_lower

    def _extract_active_token(self, raw_input: str) -> str:
        if not raw_input or raw_input[-1].isspace() or raw_input[-1] in (",", ":"):
            return ""
        # Extract last segment after comma, newline, colon, or space
        m = re.search(r'([^\s,:"\']+)$', raw_input)
        return m.group(1) if m else ""

    def suggest(self, raw_input: str) -> ProteinSuggestion:
        token = self._extract_active_token(raw_input)
        if len(token) < 2:
            return ProteinSuggestion(original_token=token)

        low = token.lower()

        # 1. Exact case-insensitive match (ALWAYS stays visible — never vanishes when finished!)
        if low in self._lookup_lower:
            canon = self._lookup_lower[low]
            aliases = self.get_synonyms(token)
            if token != canon and token.lower() == canon.lower():
                alias_note = f" · aliases: {', '.join(aliases[:3])}" if aliases else ""
                return ProteinSuggestion(
                    original_token=token,
                    suggested_name=canon,
                    ghost_hint=f"{token}  — {canon}?  [Tab]{alias_note}",
                    can_tab_accept=True,
                    is_typo_or_case=True,
                    shared_aliases=aliases,
                )
            if aliases:
                return ProteinSuggestion(
                    original_token=token,
                    suggested_name=canon,
                    ghost_hint=f"{canon} ✓  — also known as: {', '.join(aliases[:4])}",
                    can_tab_accept=False,
                    is_typo_or_case=False,
                    shared_aliases=aliases,
                )
            return ProteinSuggestion(
                original_token=token,
                suggested_name=canon,
                ghost_hint=f"{canon} ✓",
                can_tab_accept=False,
            )

        # 2. Tier-1 Prefix matches (consistent as user types p -> ps -> psp -> pspA)
        t1_prefix = [s for s in self._tier1_symbols if s.lower().startswith(low)]
        if t1_prefix:
            best = t1_prefix[0]
            alts = [s for s in t1_prefix[1:3] if s.lower() != best.lower()]
            canon = self._lookup_lower.get(best.lower(), best)
            aliases = self.get_synonyms(canon)
            alt_str = f" / {' / '.join(alts)}" if alts else ""
            alias_note = f" · aliases: {', '.join(aliases[:2])}" if aliases else ""
            return ProteinSuggestion(
                original_token=token,
                suggested_name=best,
                ghost_hint=f"{token}...  — {best}{alt_str}?  [Tab]{alias_note}",
                can_tab_accept=True,
                is_typo_or_case=True,
                shared_aliases=aliases,
                alternatives=alts,
            )

        # 3. Tier-2 Phrase prefix / word-prefix match (only for >= 4 chars so short tokens don't jump)
        if len(low) >= 4:
            t2_hits = [p for p in self._tier2_phrases if p.lower().startswith(low)]
            if t2_hits:
                best_phrase = t2_hits[0]
                canon = self._lookup_lower.get(best_phrase.lower(), best_phrase)
                label = f"{canon} ({best_phrase})" if canon != best_phrase else best_phrase
                return ProteinSuggestion(
                    original_token=token,
                    suggested_name=canon,
                    ghost_hint=f"{token}...  — {label}?  [Tab]",
                    can_tab_accept=True,
                    is_typo_or_case=True,
                )

        # 4. Bounded Levenshtein typo correction on Tier-1 symbols ONLY (never noisy descriptions!)
        # Require same first letter when token length <= 5 so "pspx" only suggests "PspA / PspC"
        max_dist = 1 if len(low) <= 4 else 2
        scored: List[Tuple[int, int, str]] = []
        for sym in self._tier1_symbols:
            s_low = sym.lower()
            if abs(len(s_low) - len(low)) > max_dist:
                continue
            if len(low) <= 5 and s_low[0] != low[0]:
                continue
            dist = _levenshtein(low, s_low)
            if dist <= max_dist:
                same_prefix = 0 if s_low[:2] == low[:2] else 1
                scored.append((dist, same_prefix, sym))

        if scored:
            scored.sort(key=lambda t: (t[0], t[1], len(t[2]), t[2].lower()))
            best_names: List[str] = []
            for _, _, sym in scored:
                canon = self._lookup_lower.get(sym.lower(), sym)
                if canon not in best_names:
                    best_names.append(canon)
                if len(best_names) >= 2:
                    break
            best = best_names[0]
            alts = best_names[1:]
            shown = " / ".join(best_names)
            aliases = self.get_synonyms(best)
            alias_note = f" · aliases: {', '.join(aliases[:2])}" if aliases else ""
            return ProteinSuggestion(
                original_token=token,
                suggested_name=best,
                ghost_hint=f"{token}  — {shown}?  [Tab]{alias_note}",
                can_tab_accept=True,
                is_typo_or_case=True,
                shared_aliases=aliases,
                alternatives=alts,
            )

        return ProteinSuggestion(original_token=token)


def apply_token_completion(raw_text: str, replacement: str) -> str:
    """Replaces ONLY the trailing active token in raw_text with replacement, preserving preceding text."""
    if not raw_text or not replacement:
        return raw_text
    m = re.search(r'([^\s,:"\']+)$', raw_text)
    if not m:
        return raw_text
    return raw_text[:m.start()] + replacement
