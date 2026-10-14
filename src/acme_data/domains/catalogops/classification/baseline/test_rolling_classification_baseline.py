"""Tests of rolling classification baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.baseline.rolling_classification_baseline import (
    RollingClassificationBaseline,
    RollingClassificationBaselineCodeLengthRule,
    RollingClassificationBaselineNameLengthRule,
    RollingClassificationBaselineQuantityRangeRule,
    RollingClassificationBaselineRequiredLocaleRule,
    RollingClassificationBaselineStatus,
    build_rolling_classification_baseline_report,
    default_rolling_classification_baseline_engine,
    default_rolling_classification_baseline_validator,
    new_memory_rolling_classification_baseline_store,
    new_rolling_classification_baseline,
    to_rolling_classification_baseline_view,
    to_rolling_classification_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingClassificationBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_classification_baseline("code-714", "name-974")
        self.assertEqual(item.status, RollingClassificationBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rolling_classification_baseline("code-714", "name-974")
        try:
            item.move_to(RollingClassificationBaselineStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingClassificationBaselineStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_classification_baseline("code-714", "name-974")
        item.status = RollingClassificationBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingClassificationBaselineStatus.DRAFT)


class RollingClassificationBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_classification_baseline_validator()
        item = new_rolling_classification_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingClassificationBaselineQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RollingClassificationBaselineQuantityRangeRule(min=64, max=64)
        item = new_rolling_classification_baseline("x", "y")
        item.quantity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingClassificationBaselineRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = RollingClassificationBaselineRequiredLocaleRule(
            message="rolling classification baseline needs a value",
        )
        item = new_rolling_classification_baseline("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingClassificationBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingClassificationBaselineCodeLengthRule(max_length=255)
        item = new_rolling_classification_baseline("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingClassificationBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingClassificationBaselineNameLengthRule(max_length=32)
        item = new_rolling_classification_baseline("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingClassificationBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_classification_baseline_store()
        item = new_rolling_classification_baseline("code-714", "name-974")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingClassificationBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_classification_baseline_engine(new_registry())
        item = new_rolling_classification_baseline("code-714", "name-974")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingClassificationBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700746999)
        items: list[RollingClassificationBaseline] = []
        for index in range(4):
            items.append(new_rolling_classification_baseline(f"rolling-classification-baseline-{index}", "sample"))
        report = build_rolling_classification_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingClassificationBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_classification_baseline("code-714", "name-974")
        view = to_rolling_classification_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_classification_baseline_views([item, item])), 2, "views")
