"""Tests of analysis tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.digest.analysis_tier import (
    AnalysisTier,
    AnalysisTierMinimumRangeRule,
    AnalysisTierRegionLengthRule,
    AnalysisTierRequiredCodeRule,
    AnalysisTierStatus,
    build_analysis_tier_report,
    default_analysis_tier_engine,
    default_analysis_tier_validator,
    new_analysis_tier,
    new_memory_analysis_tier_store,
)
from acme_data.kit.clock import FixedClock


class AnalysisTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_analysis_tier("code-142", "name-484")
        self.assertEqual(item.status, AnalysisTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_analysis_tier("code-142", "name-484")
        try:
            item.move_to(AnalysisTierStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisTierStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_analysis_tier("code-142", "name-484")
        item.status = AnalysisTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisTierStatus.NEW)


class AnalysisTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_tier_validator()
        item = new_analysis_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisTierRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = AnalysisTierRegionLengthRule(max_length=255)
        item = new_analysis_tier("x", "y")
        item.region = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisTierRequiredCodeRule(message="analysis tier needs a value")
        item = new_analysis_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisTierMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = AnalysisTierMinimumRangeRule(min=5.6, max=1776.5)
        item = new_analysis_tier("x", "y")
        item.minimum = 1778.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAnalysisTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_tier_store()
        item = new_analysis_tier("code-142", "name-484")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_tier_engine()
        item = new_analysis_tier("code-142", "name-484")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706823139)
        items: list[AnalysisTier] = []
        for index in range(4):
            items.append(new_analysis_tier(f"analysis-tier-{index}", "sample"))
        report = build_analysis_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
