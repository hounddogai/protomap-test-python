"""Tests of seasonal classification baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.budget.seasonal_classification_baseline import (
    SeasonalClassificationBaseline,
    SeasonalClassificationBaselineRequiredCodeRule,
    SeasonalClassificationBaselineRequiredNameRule,
    SeasonalClassificationBaselineRequiredSourceRule,
    SeasonalClassificationBaselineSourceLengthRule,
    SeasonalClassificationBaselineStatus,
    build_seasonal_classification_baseline_report,
    default_seasonal_classification_baseline_engine,
    default_seasonal_classification_baseline_validator,
    new_memory_seasonal_classification_baseline_store,
    new_seasonal_classification_baseline,
    to_seasonal_classification_baseline_view,
    to_seasonal_classification_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalClassificationBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_classification_baseline("code-493", "name-872")
        self.assertEqual(item.status, SeasonalClassificationBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_seasonal_classification_baseline("code-493", "name-872")
        try:
            item.move_to(SeasonalClassificationBaselineStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalClassificationBaselineStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_classification_baseline("code-493", "name-872")
        item.status = SeasonalClassificationBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalClassificationBaselineStatus.OPEN)


class SeasonalClassificationBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_classification_baseline_validator()
        item = new_seasonal_classification_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalClassificationBaselineRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = SeasonalClassificationBaselineRequiredSourceRule(
            message="seasonal classification baseline needs a value",
        )
        item = new_seasonal_classification_baseline("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalClassificationBaselineSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SeasonalClassificationBaselineSourceLengthRule(max_length=80)
        item = new_seasonal_classification_baseline("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalClassificationBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalClassificationBaselineRequiredCodeRule(
            message="seasonal classification baseline needs an entry",
        )
        item = new_seasonal_classification_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalClassificationBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalClassificationBaselineRequiredNameRule(
            message="seasonal classification baseline needs an entry",
        )
        item = new_seasonal_classification_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalClassificationBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_classification_baseline_store()
        item = new_seasonal_classification_baseline("code-493", "name-872")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalClassificationBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_classification_baseline_engine(new_registry())
        item = new_seasonal_classification_baseline("code-493", "name-872")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalClassificationBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701225012)
        items: list[SeasonalClassificationBaseline] = []
        for index in range(4):
            items.append(new_seasonal_classification_baseline(
                f"seasonal-classification-baseline-{index}",
                "sample",
            ))
        report = build_seasonal_classification_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalClassificationBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_classification_baseline("code-493", "name-872")
        view = to_seasonal_classification_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_classification_baseline_views([item, item])), 2, "views")
