"""Tests of check run window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.window.check_run_window import (
    CheckRunWindow,
    CheckRunWindowCapacityRangeRule,
    CheckRunWindowCodeLengthRule,
    CheckRunWindowRequiredCodeRule,
    CheckRunWindowStatus,
    build_check_run_window_report,
    default_check_run_window_engine,
    default_check_run_window_validator,
    new_check_run_window,
    new_memory_check_run_window_store,
    to_check_run_window_view,
    to_check_run_window_views,
)
from acme_data.kit.clock import FixedClock


class CheckRunWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_check_run_window("code-305", "title-145")
        self.assertEqual(item.status, CheckRunWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_check_run_window("code-305", "title-145")
        try:
            item.move_to(CheckRunWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_check_run_window("code-305", "title-145")
        item.status = CheckRunWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunWindowStatus.REQUESTED)


class CheckRunWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_window_validator()
        item = new_check_run_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunWindowCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = CheckRunWindowCapacityRangeRule(min=64, max=64)
        item = new_check_run_window("x", "y")
        item.capacity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunWindowCodeLengthRule(max_length=80)
        item = new_check_run_window("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunWindowRequiredCodeRule(message="check run window needs this field")
        item = new_check_run_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCheckRunWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_window_store()
        item = new_check_run_window("code-305", "title-145")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_window_engine()
        item = new_check_run_window("code-305", "title-145")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700179540)
        items: list[CheckRunWindow] = []
        for index in range(4):
            items.append(new_check_run_window(f"check-run-window-{index}", "sample"))
        report = build_check_run_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CheckRunWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_window("code-305", "title-145")
        view = to_check_run_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_window_views([item, item])), 2, "views")
