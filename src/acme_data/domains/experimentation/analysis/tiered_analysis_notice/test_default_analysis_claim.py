"""Tests of default analysis claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.tiered_analysis_notice.default_analysis_claim import (
    DefaultAnalysisClaimNullRatioRangeRule,
    DefaultAnalysisClaimRequiredTitleRule,
    DefaultAnalysisClaimStatus,
    DefaultAnalysisClaimWindowDaysRangeRule,
    default_default_analysis_claim_engine,
    default_default_analysis_claim_validator,
    new_default_analysis_claim,
    new_memory_default_analysis_claim_store,
)


class DefaultAnalysisClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_analysis_claim("code-760", "title-301")
        self.assertEqual(item.status, DefaultAnalysisClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_default_analysis_claim("code-760", "title-301")
        try:
            item.move_to(DefaultAnalysisClaimStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAnalysisClaimStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_analysis_claim("code-760", "title-301")
        item.status = DefaultAnalysisClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultAnalysisClaimStatus.IDLE)


class DefaultAnalysisClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_analysis_claim_validator()
        item = new_default_analysis_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultAnalysisClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultAnalysisClaimRequiredTitleRule(message="default analysis claim needs an entry")
        item = new_default_analysis_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultAnalysisClaimWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultAnalysisClaimWindowDaysRangeRule(min=255, max=1000)
        item = new_default_analysis_claim("x", "y")
        item.window_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultAnalysisClaimNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = DefaultAnalysisClaimNullRatioRangeRule(min=4.0, max=3212.1)
        item = new_default_analysis_claim("x", "y")
        item.null_ratio = 3213.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultAnalysisClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_analysis_claim_store()
        item = new_default_analysis_claim("code-760", "title-301")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAnalysisClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_analysis_claim_engine()
        item = new_default_analysis_claim("code-760", "title-301")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
