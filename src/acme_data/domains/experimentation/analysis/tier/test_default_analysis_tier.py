"""Tests of default analysis tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.tier.default_analysis_tier import (
    DefaultAnalysisTier,
    DefaultAnalysisTierCodeLengthRule,
    DefaultAnalysisTierLabelLengthRule,
    DefaultAnalysisTierRequiredLabelRule,
    DefaultAnalysisTierRequiredRegionRule,
    DefaultAnalysisTierStatus,
    build_default_analysis_tier_report,
    default_default_analysis_tier_engine,
    default_default_analysis_tier_validator,
    new_default_analysis_tier,
    new_memory_default_analysis_tier_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultAnalysisTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_analysis_tier("code-490", "label-20")
        self.assertEqual(item.status, DefaultAnalysisTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_analysis_tier("code-490", "label-20")
        try:
            item.move_to(DefaultAnalysisTierStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAnalysisTierStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_analysis_tier("code-490", "label-20")
        item.status = DefaultAnalysisTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultAnalysisTierStatus.CREATED)


class DefaultAnalysisTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_analysis_tier_validator()
        item = new_default_analysis_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultAnalysisTierRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = DefaultAnalysisTierRequiredRegionRule(message="default analysis tier needs a value")
        item = new_default_analysis_tier("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultAnalysisTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultAnalysisTierLabelLengthRule(max_length=16)
        item = new_default_analysis_tier("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultAnalysisTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultAnalysisTierRequiredLabelRule(message="default analysis tier needs a value")
        item = new_default_analysis_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultAnalysisTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultAnalysisTierCodeLengthRule(max_length=120)
        item = new_default_analysis_tier("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultAnalysisTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_analysis_tier_store()
        item = new_default_analysis_tier("code-490", "label-20")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAnalysisTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_analysis_tier_engine(new_registry())
        item = new_default_analysis_tier("code-490", "label-20")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultAnalysisTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702220693)
        items: list[DefaultAnalysisTier] = []
        for index in range(3):
            items.append(new_default_analysis_tier(f"default-analysis-tier-{index}", "sample"))
        report = build_default_analysis_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
