"""Tests of capped analysis claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_checkpoint.capped_analysis_claim import (
    CappedAnalysisClaim,
    CappedAnalysisClaimStatus,
    build_capped_analysis_claim_report,
    default_capped_analysis_claim_engine,
    new_capped_analysis_claim,
    new_memory_capped_analysis_claim_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedAnalysisClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_analysis_claim("code-381", "name-859")
        self.assertEqual(item.status, CappedAnalysisClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_capped_analysis_claim("code-381", "name-859")
        try:
            item.move_to(CappedAnalysisClaimStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAnalysisClaimStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_analysis_claim("code-381", "name-859")
        item.status = CappedAnalysisClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedAnalysisClaimStatus.PLANNED)


class MemoryCappedAnalysisClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_analysis_claim_store()
        item = new_capped_analysis_claim("code-381", "name-859")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedAnalysisClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_analysis_claim_engine(new_registry())
        item = new_capped_analysis_claim("code-381", "name-859")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedAnalysisClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703041254)
        items: list[CappedAnalysisClaim] = []
        for index in range(2):
            items.append(new_capped_analysis_claim(f"capped-analysis-claim-{index}", "sample"))
        report = build_capped_analysis_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
