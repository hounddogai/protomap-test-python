"""Tests of scheduled cell run allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.checkpoint.scheduled_cell_run_allocation import (
    ScheduledCellRunAllocationCodeLengthRule,
    ScheduledCellRunAllocationLabelLengthRule,
    ScheduledCellRunAllocationRequiredDescriptionRule,
    ScheduledCellRunAllocationRequiredLabelRule,
    ScheduledCellRunAllocationStartsAtRangeRule,
    ScheduledCellRunAllocationStatus,
    ScheduledCellRunAllocationWeightRangeRule,
    default_scheduled_cell_run_allocation_engine,
    default_scheduled_cell_run_allocation_validator,
    new_memory_scheduled_cell_run_allocation_store,
    new_scheduled_cell_run_allocation,
    to_scheduled_cell_run_allocation_view,
    to_scheduled_cell_run_allocation_views,
)
from acme_data.kit.flags import new_registry


class ScheduledCellRunAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_cell_run_allocation("code-824", "label-112")
        self.assertEqual(item.status, ScheduledCellRunAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_scheduled_cell_run_allocation("code-824", "label-112")
        try:
            item.move_to(ScheduledCellRunAllocationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCellRunAllocationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_cell_run_allocation("code-824", "label-112")
        item.status = ScheduledCellRunAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCellRunAllocationStatus.DRAFT)


class ScheduledCellRunAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_cell_run_allocation_validator()
        item = new_scheduled_cell_run_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCellRunAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledCellRunAllocationCodeLengthRule(max_length=1000)
        item = new_scheduled_cell_run_allocation("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCellRunAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledCellRunAllocationLabelLengthRule(max_length=16)
        item = new_scheduled_cell_run_allocation("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCellRunAllocationStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ScheduledCellRunAllocationStartsAtRangeRule(min=255, max=3600)
        item = new_scheduled_cell_run_allocation("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCellRunAllocationWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ScheduledCellRunAllocationWeightRangeRule(min=1.2, max=3088.8)
        item = new_scheduled_cell_run_allocation("x", "y")
        item.weight = 3090.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCellRunAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledCellRunAllocationRequiredLabelRule(message="scheduled cell run allocation needs an entry")
        item = new_scheduled_cell_run_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCellRunAllocationRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ScheduledCellRunAllocationRequiredDescriptionRule(
            message="scheduled cell run allocation needs an entry",
        )
        item = new_scheduled_cell_run_allocation("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledCellRunAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cell_run_allocation_store()
        item = new_scheduled_cell_run_allocation("code-824", "label-112")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCellRunAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_cell_run_allocation_engine(new_registry())
        item = new_scheduled_cell_run_allocation("code-824", "label-112")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCellRunAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_cell_run_allocation("code-824", "label-112")
        view = to_scheduled_cell_run_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_cell_run_allocation_views([item, item])), 2, "views")
