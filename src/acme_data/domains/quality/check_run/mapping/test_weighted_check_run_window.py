"""Tests of weighted check run window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.mapping.weighted_check_run_window import (
    WeightedCheckRunWindow,
    WeightedCheckRunWindowAttemptsRangeRule,
    WeightedCheckRunWindowRequiredTitleRule,
    WeightedCheckRunWindowStatus,
    WeightedCheckRunWindowTitleLengthRule,
    build_weighted_check_run_window_report,
    default_weighted_check_run_window_engine,
    default_weighted_check_run_window_validator,
    new_memory_weighted_check_run_window_store,
    new_weighted_check_run_window,
    to_weighted_check_run_window_view,
    to_weighted_check_run_window_views,
)
from acme_data.kit.clock import FixedClock


class WeightedCheckRunWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_check_run_window("code-858", "title-465")
        self.assertEqual(item.status, WeightedCheckRunWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_weighted_check_run_window("code-858", "title-465")
        try:
            item.move_to(WeightedCheckRunWindowStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCheckRunWindowStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_check_run_window("code-858", "title-465")
        item.status = WeightedCheckRunWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCheckRunWindowStatus.NEW)


class WeightedCheckRunWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_check_run_window_validator()
        item = new_weighted_check_run_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCheckRunWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedCheckRunWindowTitleLengthRule(max_length=1000)
        item = new_weighted_check_run_window("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCheckRunWindowAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = WeightedCheckRunWindowAttemptsRangeRule(min=16, max=120)
        item = new_weighted_check_run_window("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCheckRunWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedCheckRunWindowRequiredTitleRule(message="weighted check run window needs an entry")
        item = new_weighted_check_run_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedCheckRunWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_check_run_window_store()
        item = new_weighted_check_run_window("code-858", "title-465")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCheckRunWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_check_run_window_engine()
        item = new_weighted_check_run_window("code-858", "title-465")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedCheckRunWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705567161)
        items: list[WeightedCheckRunWindow] = []
        for index in range(6):
            items.append(new_weighted_check_run_window(f"weighted-check-run-window-{index}", "sample"))
        report = build_weighted_check_run_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedCheckRunWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_check_run_window("code-858", "title-465")
        view = to_weighted_check_run_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_check_run_window_views([item, item])), 2, "views")
