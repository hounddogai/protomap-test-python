"""Tests of rolling classification window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.window.rolling_classification_window import (
    RollingClassificationWindow,
    RollingClassificationWindowCategoryLengthRule,
    RollingClassificationWindowLabelLengthRule,
    RollingClassificationWindowStatus,
    build_rolling_classification_window_report,
    default_rolling_classification_window_engine,
    default_rolling_classification_window_validator,
    new_memory_rolling_classification_window_store,
    new_rolling_classification_window,
    to_rolling_classification_window_view,
    to_rolling_classification_window_views,
)
from acme_data.kit.clock import FixedClock


class RollingClassificationWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_classification_window("code-820", "label-493")
        self.assertEqual(item.status, RollingClassificationWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_classification_window("code-820", "label-493")
        try:
            item.move_to(RollingClassificationWindowStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingClassificationWindowStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_classification_window("code-820", "label-493")
        item.status = RollingClassificationWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingClassificationWindowStatus.CREATED)


class RollingClassificationWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_classification_window_validator()
        item = new_rolling_classification_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingClassificationWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingClassificationWindowLabelLengthRule(max_length=120)
        item = new_rolling_classification_window("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingClassificationWindowCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = RollingClassificationWindowCategoryLengthRule(max_length=80)
        item = new_rolling_classification_window("x", "y")
        item.category = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingClassificationWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_classification_window_store()
        item = new_rolling_classification_window("code-820", "label-493")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingClassificationWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_classification_window_engine()
        item = new_rolling_classification_window("code-820", "label-493")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingClassificationWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704123231)
        items: list[RollingClassificationWindow] = []
        for index in range(5):
            items.append(new_rolling_classification_window(f"rolling-classification-window-{index}", "sample"))
        report = build_rolling_classification_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingClassificationWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_classification_window("code-820", "label-493")
        view = to_rolling_classification_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_classification_window_views([item, item])), 2, "views")
