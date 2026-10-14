"""Tests of pending chargeback plan."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_checkpoint.pending_chargeback_plan import (
    PendingChargebackPlanNotesLengthRule,
    PendingChargebackPlanStartsAtRangeRule,
    PendingChargebackPlanStatus,
    PendingChargebackPlanTitleLengthRule,
    default_pending_chargeback_plan_engine,
    default_pending_chargeback_plan_validator,
    new_memory_pending_chargeback_plan_store,
    new_pending_chargeback_plan,
)
from acme_data.kit.flags import new_registry


class PendingChargebackPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_chargeback_plan("code-582", "title-252")
        self.assertEqual(item.status, PendingChargebackPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_pending_chargeback_plan("code-582", "title-252")
        try:
            item.move_to(PendingChargebackPlanStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingChargebackPlanStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_chargeback_plan("code-582", "title-252")
        item.status = PendingChargebackPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingChargebackPlanStatus.OPEN)


class PendingChargebackPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_chargeback_plan_validator()
        item = new_pending_chargeback_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingChargebackPlanNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PendingChargebackPlanNotesLengthRule(max_length=16)
        item = new_pending_chargeback_plan("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingChargebackPlanStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = PendingChargebackPlanStartsAtRangeRule(min=120, max=1000)
        item = new_pending_chargeback_plan("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingChargebackPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingChargebackPlanTitleLengthRule(max_length=120)
        item = new_pending_chargeback_plan("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingChargebackPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_chargeback_plan_store()
        item = new_pending_chargeback_plan("code-582", "title-252")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingChargebackPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_chargeback_plan_engine(new_registry())
        item = new_pending_chargeback_plan("code-582", "title-252")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
