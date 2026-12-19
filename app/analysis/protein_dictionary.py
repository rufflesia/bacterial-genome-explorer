from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from typing import Dict, List, Optional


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


@dataclass
class ProteinSuggestion:
    original_token: str
    suggested_name: Optional[str] = None
    ghost_hint: str = ""
    is_typo_or_case: bool = False
    shared_aliases: List[str] = field(default_factory=list)


class ProteinDictionary:
    def __init__(self, extra_terms: Optional[List[str]] = None) -> None:
        self.canonical_to_aliases: Dict[str, List[str]] = {
            k: list(v) for k, v in CORE_PROTEIN_DICTIONARY.items()
        }
        self._lookup_lower: Dict[str, str] = {}
        self._all_names: List[str] = []
        self._rebuild_index(extra_terms or [])

    def update_project_terms(self, terms: List[str]) -> None:
        self._rebuild_index(terms)

    def _rebuild_index(self, extra_terms: List[str]) -> None:
        self._lookup_lower.clear()
        all_set: Dict[str, str] = {}
        for canon, aliases in self.canonical_to_aliases.items():
            self._lookup_lower[canon.lower()] = canon
            all_set[canon.lower()] = canon
            for al in aliases:
                self._lookup_lower[al.lower()] = canon
                all_set.setdefault(al.lower(), al)
        for term in extra_terms:
            t = term.strip()
            if not t or len(t) < 2 or len(t) > 64:
                continue
            low = t.lower()
            if low not in self._lookup_lower:
                self._lookup_lower[low] = t
                all_set[low] = t
        self._all_names = list(all_set.values())

    def get_synonyms(self, name: str) -> List[str]:
        canon = self._lookup_lower.get(name.strip().lower())
        if not canon:
            return []
        aliases = self.canonical_to_aliases.get(canon, [])
        return [a for a in ([canon] + aliases) if a.lower() != name.strip().lower()]

    def is_known_protein(self, token: str) -> bool:
        return token.strip().lower() in self._lookup_lower

    def suggest(self, raw_input: str) -> ProteinSuggestion:
        text = raw_input.strip()
        if not text:
            return ProteinSuggestion(original_token="")

        # Extract last active token (after last comma, colon, or space)
        token = text.replace(",", " ").replace(":", " ").split()[-1].strip().strip('"').strip("'")
        if len(token) < 2:
            return ProteinSuggestion(original_token=token)

        low = token.lower()

        # 1. Exact case-insensitive match: check case mismatch or shared aliases
        if low in self._lookup_lower:
            canon = self._lookup_lower[low]
            aliases = self.get_synonyms(token)
            if token != canon and token.lower() == canon.lower():
                alias_note = f" | aliases: {', '.join(aliases[:3])}" if aliases else ""
                return ProteinSuggestion(
                    original_token=token,
                    suggested_name=canon,
                    ghost_hint=f"{token}  — {canon}?{alias_note}",
                    is_typo_or_case=True,
                    shared_aliases=aliases,
                )
            if aliases:
                return ProteinSuggestion(
                    original_token=token,
                    suggested_name=canon,
                    ghost_hint=f"{token}  — also known as: {', '.join(aliases[:4])}",
                    is_typo_or_case=False,
                    shared_aliases=aliases,
                )
            return ProteinSuggestion(original_token=token, suggested_name=canon)

        # 2. Prefix completion (e.g. "ps" -> "ps... — PspA?")
        prefix_matches = [n for n in self._all_names if n.lower().startswith(low)]
        if prefix_matches:
            best = sorted(prefix_matches, key=lambda x: (len(x), x))[0]
            canon = self._lookup_lower.get(best.lower(), best)
            aliases = self.get_synonyms(canon)
            alias_note = f" (aliases: {', '.join(aliases[:2])})" if aliases else ""
            return ProteinSuggestion(
                original_token=token,
                suggested_name=best,
                ghost_hint=f"{token}...  — {best}?{alias_note}",
                is_typo_or_case=True,
                shared_aliases=aliases,
            )

        # 3. Fuzzy typo detection (e.g. "pspp" -> "pspA?", "rpbB" -> "rpoB?")
        short_names = [n for n in self._all_names if len(n) <= 24]
        lower_map = {n.lower(): n for n in short_names}
        close = difflib.get_close_matches(low, list(lower_map.keys()), n=3, cutoff=0.62)
        if close:
            best_names = []
            for key in close:
                cand = self._lookup_lower.get(key, lower_map[key])
                if cand not in best_names:
                    best_names.append(cand)
            best = best_names[0]
            aliases = self.get_synonyms(best)
            shown = " / ".join(best_names[:2])
            alias_note = f" | aliases: {', '.join(aliases[:2])}" if aliases else ""
            return ProteinSuggestion(
                original_token=token,
                suggested_name=best,
                ghost_hint=f"{token}  — {shown}?{alias_note}",
                is_typo_or_case=True,
                shared_aliases=aliases,
            )

        return ProteinSuggestion(original_token=token)
