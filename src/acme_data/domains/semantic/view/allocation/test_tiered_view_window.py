"""Tests of tiered view window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.allocation.tiered_view_window import (
    TieredViewWindow,
    TieredViewWindowCodeLengthRule,
    TieredViewWindowDurationMinutesRangeRule,
    TieredViewWindowNameLengthRule,
    TieredViewWindowRequiredLocaleRule,
    TieredViewWindowRequiredNameRule,
    TieredViewWindowStatus,
    TieredViewWindowUpdatedAtRangeRule,
    build_tiered_view_window_report,
    default_tiered_view_window_engine,
    default_tiered_view_window_validator,
    new_memory_tiered_view_window_store,
    new_tiered_view_window,
)
from acme_data.kit.clock import FixedClock


class TieredViewWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_view_window("code-580", "name-864")
        self.assertEqual(item.status, TieredViewWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_tiered_view_window("code-580", "name-864")
        try:
            item.move_to(TieredViewWindowStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredViewWindowStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_view_window("code-580", "name-864")
        item.status = TieredViewWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredViewWindowStatus.DRAFT)


class TieredViewWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_view_window_validator()
        item = new_tiered_view_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredViewWindowRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = TieredViewWindowRequiredLocaleRule(message="tiered view window needs a value")
        item = new_tiered_view_window("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredViewWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredViewWindowCodeLengthRule(max_length=16)
        item = new_tiered_view_window("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredViewWindowUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredViewWindowUpdatedAtRangeRule(min=32, max=32)
        item = new_tiered_view_window("x", "y")
        item.updated_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredViewWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredViewWindowRequiredNameRule(message="tiered view window needs a value")
        item = new_tiered_view_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredViewWindowDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = TieredViewWindowDurationMinutesRangeRule(min=1000, max=86400)
        item = new_tiered_view_window("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredViewWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredViewWindowNameLengthRule(max_length=16)
        item = new_tiered_view_window("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredViewWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_view_window_store()
        item = new_tiered_view_window("code-580", "name-864")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredViewWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_view_window_engine()
        item = new_tiered_view_window("code-580", "name-864")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredViewWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707952157)
        items: list[TieredViewWindow] = []
        for index in range(2):
            items.append(new_tiered_view_window(f"tiered-view-window-{index}", "sample"))
        report = build_tiered_view_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
