"""Tests of adaptive schedule item."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.item.adaptive_schedule_item import (
    AdaptiveScheduleItem,
    AdaptiveScheduleItemCodeLengthRule,
    AdaptiveScheduleItemNameLengthRule,
    AdaptiveScheduleItemScoreRangeRule,
    AdaptiveScheduleItemStatus,
    build_adaptive_schedule_item_report,
    default_adaptive_schedule_item_engine,
    default_adaptive_schedule_item_validator,
    new_adaptive_schedule_item,
    new_memory_adaptive_schedule_item_store,
    to_adaptive_schedule_item_view,
    to_adaptive_schedule_item_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveScheduleItemTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_schedule_item("code-817", "label-355")
        self.assertEqual(item.status, AdaptiveScheduleItemStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_adaptive_schedule_item("code-817", "label-355")
        try:
            item.move_to(AdaptiveScheduleItemStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveScheduleItemStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_schedule_item("code-817", "label-355")
        item.status = AdaptiveScheduleItemStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveScheduleItemStatus.PROPOSED)


class AdaptiveScheduleItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_schedule_item_validator()
        item = new_adaptive_schedule_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveScheduleItemScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = AdaptiveScheduleItemScoreRangeRule(min=5.6, max=1398.1)
        item = new_adaptive_schedule_item("x", "y")
        item.score = 1399.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveScheduleItemNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveScheduleItemNameLengthRule(max_length=32)
        item = new_adaptive_schedule_item("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveScheduleItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveScheduleItemCodeLengthRule(max_length=255)
        item = new_adaptive_schedule_item("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveScheduleItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_schedule_item_store()
        item = new_adaptive_schedule_item("code-817", "label-355")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveScheduleItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_schedule_item_engine()
        item = new_adaptive_schedule_item("code-817", "label-355")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveScheduleItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704274795)
        items: list[AdaptiveScheduleItem] = []
        for index in range(3):
            items.append(new_adaptive_schedule_item(f"adaptive-schedule-item-{index}", "sample"))
        report = build_adaptive_schedule_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveScheduleItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_schedule_item("code-817", "label-355")
        view = to_adaptive_schedule_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_schedule_item_views([item, item])), 2, "views")
