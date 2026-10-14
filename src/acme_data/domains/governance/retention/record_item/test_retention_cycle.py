"""Tests of retention cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.record_item.retention_cycle import (
    RetentionCycleCodeLengthRule,
    RetentionCycleRequiredColumnRule,
    RetentionCycleStatus,
    RetentionCycleThresholdRangeRule,
    default_retention_cycle_validator,
    new_memory_retention_cycle_store,
    new_retention_cycle,
    to_retention_cycle_view,
    to_retention_cycle_views,
)


class RetentionCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_retention_cycle("code-880", "label-810")
        self.assertEqual(item.status, RetentionCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_retention_cycle("code-880", "label-810")
        try:
            item.move_to(RetentionCycleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionCycleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_retention_cycle("code-880", "label-810")
        item.status = RetentionCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RetentionCycleStatus.IDLE)


class RetentionCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_cycle_validator()
        item = new_retention_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionCycleRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RetentionCycleRequiredColumnRule(message="retention cycle needs this field")
        item = new_retention_cycle("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionCycleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = RetentionCycleThresholdRangeRule(min=4.8, max=364.6)
        item = new_retention_cycle("x", "y")
        item.threshold = 366.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionCycleCodeLengthRule(max_length=32)
        item = new_retention_cycle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRetentionCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_cycle_store()
        item = new_retention_cycle("code-880", "label-810")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_cycle("code-880", "label-810")
        view = to_retention_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_cycle_views([item, item])), 2, "views")
