"""Multi-level matching engine for RFP cases."""

from typing import Callable, Optional

from rfp_agent.models import CaseRecord, MatchResult, MatchLevel
from rfp_agent.kb.store import KnowledgeStore
from rfp_agent.parser.normalizer import normalize_case_id, extract_base_id
from rfp_agent.engine.confidence import compute_confidence


class Matcher:
    """Match incoming cases against the knowledge base using multi-level strategy."""

    def __init__(self, store: KnowledgeStore, vector_store=None):
        self.store = store
        self.vector_store = vector_store
        self._exact_cache: dict[str, list[CaseRecord]] = {}

    def match(self, case: CaseRecord) -> MatchResult:
        """Run all match levels and return the best result."""
        result = self._try_exact_match(case)
        if result:
            return result

        result = self._try_fuzzy_id_match(case)
        if result:
            return result

        if self.vector_store:
            result = self._try_semantic_match(case)
            if result:
                return result

        return MatchResult(
            source_case=case,
            matched_case=None,
            match_level=MatchLevel.NEW_CASE,
            confidence=0.0,
            notes="No match found in knowledge base",
        )

    def match_batch(
        self,
        cases: list[CaseRecord],
        on_progress: Optional[Callable[[int, int, int], None]] = None,
    ) -> list[MatchResult]:
        """Match cases with optimized two-phase approach.

        Phase 1: batch exact + fuzzy ID matching (SQLite only, fast).
        Phase 2: semantic search only for unmatched cases (ChromaDB, slow).

        on_progress(done, total, exact_count) is called periodically.
        """
        total = len(cases)
        results: list[Optional[MatchResult]] = [None] * total
        exact_count = 0
        unmatched_indices: list[int] = []

        # Phase 1: exact + fuzzy (SQLite only — fast)
        for i, case in enumerate(cases):
            r = self._try_exact_match(case)
            if r:
                results[i] = r
                exact_count += 1
            else:
                r = self._try_fuzzy_id_match(case)
                if r:
                    results[i] = r
                    exact_count += 1
                else:
                    unmatched_indices.append(i)

            if on_progress and (i + 1) % 200 == 0:
                on_progress(i + 1, total, exact_count)

        if on_progress:
            on_progress(total, total, exact_count)

        # Phase 2: batch semantic search for unmatched (one ChromaDB call)
        if self.vector_store and unmatched_indices:
            query_texts = [cases[idx].requirement_text for idx in unmatched_indices]
            all_hits = self.vector_store.search_batch(query_texts, n_results=3)

            for count, (idx, hits) in enumerate(zip(unmatched_indices, all_hits)):
                case = cases[idx]
                matched = False
                if hits:
                    best_id, score = hits[0]
                    matched_cases = self._find_exact_cached(normalize_case_id(best_id))
                    if matched_cases:
                        mc = matched_cases[0]
                        if score >= 0.7:
                            level = MatchLevel.SEMANTIC_HIGH if score >= 0.9 else MatchLevel.SEMANTIC_MID
                            results[idx] = MatchResult(
                                source_case=case,
                                matched_case=mc,
                                match_level=level,
                                confidence=compute_confidence(level, score),
                                similarity_score=score,
                                notes=f"Semantic match (score={score:.3f}): {mc.case_id}",
                            )
                            matched = True
                if not matched:
                    results[idx] = MatchResult(
                        source_case=case,
                        matched_case=None,
                        match_level=MatchLevel.NEW_CASE,
                        confidence=0.0,
                        notes="No match found in knowledge base",
                    )
        else:
            for idx in unmatched_indices:
                results[idx] = MatchResult(
                    source_case=cases[idx],
                    matched_case=None,
                    match_level=MatchLevel.NEW_CASE,
                    confidence=0.0,
                    notes="No match found in knowledge base",
                )

        return results

    def _try_exact_match(self, case: CaseRecord) -> Optional[MatchResult]:
        normalized = normalize_case_id(case.case_id)
        matches = self._find_exact_cached(normalized)
        if not matches:
            return None
        best = self._pick_best(matches, case)
        return MatchResult(
            source_case=case,
            matched_case=best,
            match_level=MatchLevel.EXACT,
            confidence=compute_confidence(MatchLevel.EXACT),
            notes=f"Exact match: {best.case_id} from {best.source_file}",
        )

    def _try_fuzzy_id_match(self, case: CaseRecord) -> Optional[MatchResult]:
        base = extract_base_id(case.case_id)
        matches = self.store.find_by_base_id(base)
        exact_norm = normalize_case_id(case.case_id)
        matches = [m for m in matches if normalize_case_id(m.case_id) != exact_norm]
        if not matches:
            return None
        best = self._pick_best(matches, case)
        return MatchResult(
            source_case=case,
            matched_case=best,
            match_level=MatchLevel.FUZZY_ID,
            confidence=compute_confidence(MatchLevel.FUZZY_ID),
            notes=f"Fuzzy ID match: {best.case_id} (version variant) from {best.source_file}",
        )

    def _try_semantic_match(self, case: CaseRecord) -> Optional[MatchResult]:
        results = self.vector_store.search(case.requirement_text, n_results=3)
        if not results:
            return None

        best_id, score = results[0]
        matched_cases = self._find_exact_cached(normalize_case_id(best_id))
        if not matched_cases:
            return None

        matched = matched_cases[0]
        if score >= 0.9:
            level = MatchLevel.SEMANTIC_HIGH
        elif score >= 0.7:
            level = MatchLevel.SEMANTIC_MID
        else:
            return None

        return MatchResult(
            source_case=case,
            matched_case=matched,
            match_level=level,
            confidence=compute_confidence(level, score),
            similarity_score=score,
            notes=f"Semantic match (score={score:.3f}): {matched.case_id}",
        )

    def deep_search(self, case: CaseRecord, n_results: int = 5) -> list[tuple[CaseRecord, float]]:
        """Search knowledge base broadly for any related cases, ignoring thresholds."""
        results = []
        if not self.vector_store:
            return results

        hits = self.vector_store.search(case.requirement_text, n_results=n_results)
        for hit_id, score in hits:
            matched_cases = self._find_exact_cached(normalize_case_id(hit_id))
            if matched_cases:
                results.append((matched_cases[0], score))
        return results

    def _find_exact_cached(self, normalized_id: str) -> list[CaseRecord]:
        """Cache SQLite lookups to avoid repeated queries for the same ID."""
        if normalized_id not in self._exact_cache:
            self._exact_cache[normalized_id] = self.store.find_exact(normalized_id)
        return self._exact_cache[normalized_id]

    def _pick_best(self, matches: list[CaseRecord], source: CaseRecord) -> CaseRecord:
        """Pick the best match when multiple exist (prefer same operator, then most recent)."""
        same_op = [m for m in matches if m.operator == source.operator]
        if same_op:
            return same_op[0]
        return matches[0]
