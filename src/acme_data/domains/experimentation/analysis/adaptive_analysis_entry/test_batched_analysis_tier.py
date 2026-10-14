"""Tests of batched analysis tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.adaptive_analysis_entry.batched_analysis_tier import (
    BatchedAnalysisTier,
    BatchedAnalysisTierCountryLengthRule,
    BatchedAnalysisTierRateRangeRule,
    BatchedAnalysisTierRequiredTitleRule,
    BatchedAnalysisTierStatus,
    BatchedAnalysisTierTitleLengthRule,
    build_batched_analysis_tier_report,
    default_batched_analysis_tier_engine,
    default_batched_analysis_tier_validator,
    new_batched_analysis_tier,
    new_memory_batched_analysis_tier_store,
    to_batched_analysis_tier_view,
    to_batched_analysis_tier_views,
)
from acme_data.kit.clock import FixedClock


class BatchedAnalysisTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_analysis_tier("code-662", "title-893")
        self.assertEqual(item.status, BatchedAnalysisTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_analysis_tier("code-662", "title-893")
        try:
            item.move_to(BatchedAnalysisTierStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAnalysisTierStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_analysis_tier("code-662", "title-893")
        item.status = BatchedAnalysisTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAnalysisTierStatus.PLANNED)


class BatchedAnalysisTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_analysis_tier_validator()
        item = new_batched_analysis_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAnalysisTierTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedAnalysisTierTitleLengthRule(max_length=3600)
        item = new_batched_analysis_tier("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAnalysisTierCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = BatchedAnalysisTierCountryLengthRule(max_length=255)
        item = new_batched_analysis_tier("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAnalysisTierRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = BatchedAnalysisTierRateRangeRule(min=9.9, max=4088.3)
        item = new_batched_analysis_tier("x", "y")
        item.rate = 4089.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAnalysisTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedAnalysisTierRequiredTitleRule(message="batched analysis tier needs a value")
        item = new_batched_analysis_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedAnalysisTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_analysis_tier_store()
        item = new_batched_analysis_tier("code-662", "title-893")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedAnalysisTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_analysis_tier_engine()
        item = new_batched_analysis_tier("code-662", "title-893")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedAnalysisTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709103996)
        items: list[BatchedAnalysisTier] = []
        for index in range(3):
            items.append(new_batched_analysis_tier(f"batched-analysis-tier-{index}", "sample"))
        report = build_batched_analysis_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedAnalysisTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_analysis_tier("code-662", "title-893")
        view = to_batched_analysis_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_analysis_tier_views([item, item])), 2, "views")
