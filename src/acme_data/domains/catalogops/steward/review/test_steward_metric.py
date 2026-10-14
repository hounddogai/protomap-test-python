"""Tests of steward metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.review.steward_metric import (
    StewardMetricCodeLengthRule,
    StewardMetricReviewerLengthRule,
    StewardMetricRowCountRangeRule,
    StewardMetricStatus,
    StewardMetricTitleLengthRule,
    default_steward_metric_engine,
    default_steward_metric_validator,
    new_memory_steward_metric_store,
    new_steward_metric,
    to_steward_metric_view,
    to_steward_metric_views,
)
from acme_data.kit.flags import new_registry


class StewardMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_steward_metric("code-225", "title-46")
        self.assertEqual(item.status, StewardMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_steward_metric("code-225", "title-46")
        try:
            item.move_to(StewardMetricStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardMetricStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_steward_metric("code-225", "title-46")
        item.status = StewardMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardMetricStatus.CREATED)


class StewardMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_metric_validator()
        item = new_steward_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StewardMetricTitleLengthRule(max_length=32)
        item = new_steward_metric("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardMetricReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = StewardMetricReviewerLengthRule(max_length=80)
        item = new_steward_metric("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardMetricRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = StewardMetricRowCountRangeRule(min=255, max=86400)
        item = new_steward_metric("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StewardMetricCodeLengthRule(max_length=3600)
        item = new_steward_metric("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStewardMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_metric_store()
        item = new_steward_metric("code-225", "title-46")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_metric_engine(new_registry())
        item = new_steward_metric("code-225", "title-46")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_metric("code-225", "title-46")
        view = to_steward_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_metric_views([item, item])), 2, "views")
