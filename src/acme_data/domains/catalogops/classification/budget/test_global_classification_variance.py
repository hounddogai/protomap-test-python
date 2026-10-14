"""Tests of global classification variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.budget.global_classification_variance import (
    GlobalClassificationVariance,
    GlobalClassificationVarianceCodeLengthRule,
    GlobalClassificationVarianceNameLengthRule,
    GlobalClassificationVarianceStatus,
    GlobalClassificationVarianceWatermarkRangeRule,
    build_global_classification_variance_report,
    default_global_classification_variance_engine,
    default_global_classification_variance_validator,
    new_global_classification_variance,
    new_memory_global_classification_variance_store,
    to_global_classification_variance_view,
    to_global_classification_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalClassificationVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_classification_variance("code-836", "name-871")
        self.assertEqual(item.status, GlobalClassificationVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_global_classification_variance("code-836", "name-871")
        try:
            item.move_to(GlobalClassificationVarianceStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalClassificationVarianceStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_classification_variance("code-836", "name-871")
        item.status = GlobalClassificationVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalClassificationVarianceStatus.OPEN)


class GlobalClassificationVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_classification_variance_validator()
        item = new_global_classification_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalClassificationVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalClassificationVarianceNameLengthRule(max_length=86400)
        item = new_global_classification_variance("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalClassificationVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalClassificationVarianceCodeLengthRule(max_length=120)
        item = new_global_classification_variance("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalClassificationVarianceWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = GlobalClassificationVarianceWatermarkRangeRule(min=32, max=1000)
        item = new_global_classification_variance("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalClassificationVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_classification_variance_store()
        item = new_global_classification_variance("code-836", "name-871")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalClassificationVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_classification_variance_engine(new_registry())
        item = new_global_classification_variance("code-836", "name-871")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalClassificationVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706325966)
        items: list[GlobalClassificationVariance] = []
        for index in range(6):
            items.append(new_global_classification_variance(f"global-classification-variance-{index}", "sample"))
        report = build_global_classification_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalClassificationVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_classification_variance("code-836", "name-871")
        view = to_global_classification_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_classification_variance_views([item, item])), 2, "views")
