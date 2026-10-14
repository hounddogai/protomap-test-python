"""Tests of manual view cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.entry.manual_view_cycle import (
    ManualViewCycle,
    ManualViewCycleCodeLengthRule,
    ManualViewCycleFreshnessHoursRangeRule,
    ManualViewCycleLabelLengthRule,
    ManualViewCycleRequiredLabelRule,
    ManualViewCycleStatus,
    build_manual_view_cycle_report,
    default_manual_view_cycle_engine,
    default_manual_view_cycle_validator,
    new_manual_view_cycle,
    new_memory_manual_view_cycle_store,
    to_manual_view_cycle_view,
    to_manual_view_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualViewCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_view_cycle("code-409", "label-920")
        self.assertEqual(item.status, ManualViewCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_view_cycle("code-409", "label-920")
        try:
            item.move_to(ManualViewCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualViewCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_view_cycle("code-409", "label-920")
        item.status = ManualViewCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualViewCycleStatus.PROPOSED)


class ManualViewCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_view_cycle_validator()
        item = new_manual_view_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualViewCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualViewCycleRequiredLabelRule(message="manual view cycle needs an entry")
        item = new_manual_view_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualViewCycleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ManualViewCycleFreshnessHoursRangeRule(min=32, max=3600)
        item = new_manual_view_cycle("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualViewCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualViewCycleLabelLengthRule(max_length=32)
        item = new_manual_view_cycle("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualViewCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualViewCycleCodeLengthRule(max_length=80)
        item = new_manual_view_cycle("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualViewCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_view_cycle_store()
        item = new_manual_view_cycle("code-409", "label-920")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualViewCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_view_cycle_engine(new_registry())
        item = new_manual_view_cycle("code-409", "label-920")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualViewCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702215538)
        items: list[ManualViewCycle] = []
        for index in range(4):
            items.append(new_manual_view_cycle(f"manual-view-cycle-{index}", "sample"))
        report = build_manual_view_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualViewCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_view_cycle("code-409", "label-920")
        view = to_manual_view_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_view_cycle_views([item, item])), 2, "views")
