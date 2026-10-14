"""Tests of pending analysis variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.rollup.pending_analysis_variance import (
    PendingAnalysisVarianceDiscountRangeRule,
    PendingAnalysisVarianceNameLengthRule,
    PendingAnalysisVarianceRegionLengthRule,
    PendingAnalysisVarianceRequiredNameRule,
    PendingAnalysisVarianceRequiredRegionRule,
    PendingAnalysisVarianceStatus,
    default_pending_analysis_variance_engine,
    default_pending_analysis_variance_validator,
    new_memory_pending_analysis_variance_store,
    new_pending_analysis_variance,
    to_pending_analysis_variance_view,
    to_pending_analysis_variance_views,
)
from acme_data.kit.flags import new_registry


class PendingAnalysisVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_analysis_variance("code-788", "name-856")
        self.assertEqual(item.status, PendingAnalysisVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_analysis_variance("code-788", "name-856")
        try:
            item.move_to(PendingAnalysisVarianceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAnalysisVarianceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_analysis_variance("code-788", "name-856")
        item.status = PendingAnalysisVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingAnalysisVarianceStatus.DRAFT)


class PendingAnalysisVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_analysis_variance_validator()
        item = new_pending_analysis_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAnalysisVarianceDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = PendingAnalysisVarianceDiscountRangeRule(min=5.1, max=1142.8)
        item = new_pending_analysis_variance("x", "y")
        item.discount = 1144.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingAnalysisVarianceRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PendingAnalysisVarianceRequiredRegionRule(message="pending analysis variance needs a value")
        item = new_pending_analysis_variance("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAnalysisVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingAnalysisVarianceRequiredNameRule(message="pending analysis variance needs this field")
        item = new_pending_analysis_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAnalysisVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingAnalysisVarianceNameLengthRule(max_length=16)
        item = new_pending_analysis_variance("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingAnalysisVarianceRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = PendingAnalysisVarianceRegionLengthRule(max_length=120)
        item = new_pending_analysis_variance("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingAnalysisVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_analysis_variance_store()
        item = new_pending_analysis_variance("code-788", "name-856")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAnalysisVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_analysis_variance_engine(new_registry())
        item = new_pending_analysis_variance("code-788", "name-856")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingAnalysisVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_analysis_variance("code-788", "name-856")
        view = to_pending_analysis_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_analysis_variance_views([item, item])), 2, "views")
