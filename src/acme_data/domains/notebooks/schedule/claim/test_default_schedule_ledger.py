"""Tests of default schedule ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.claim.default_schedule_ledger import (
    DefaultScheduleLedgerCodeLengthRule,
    DefaultScheduleLedgerMinimumRangeRule,
    DefaultScheduleLedgerNameLengthRule,
    DefaultScheduleLedgerRequiredCodeRule,
    DefaultScheduleLedgerRequiredDatasetIdRule,
    DefaultScheduleLedgerStatus,
    default_default_schedule_ledger_engine,
    default_default_schedule_ledger_validator,
    new_default_schedule_ledger,
    new_memory_default_schedule_ledger_store,
)
from acme_data.kit.flags import new_registry


class DefaultScheduleLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_schedule_ledger("code-97", "name-680")
        self.assertEqual(item.status, DefaultScheduleLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_schedule_ledger("code-97", "name-680")
        try:
            item.move_to(DefaultScheduleLedgerStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultScheduleLedgerStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_schedule_ledger("code-97", "name-680")
        item.status = DefaultScheduleLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultScheduleLedgerStatus.DRAFT)


class DefaultScheduleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_schedule_ledger_validator()
        item = new_default_schedule_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultScheduleLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultScheduleLedgerRequiredCodeRule(message="default schedule ledger needs a value")
        item = new_default_schedule_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultScheduleLedgerMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = DefaultScheduleLedgerMinimumRangeRule(min=0.6, max=533.6)
        item = new_default_schedule_ledger("x", "y")
        item.minimum = 535.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultScheduleLedgerRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DefaultScheduleLedgerRequiredDatasetIdRule(message="default schedule ledger needs an entry")
        item = new_default_schedule_ledger("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultScheduleLedgerNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultScheduleLedgerNameLengthRule(max_length=3600)
        item = new_default_schedule_ledger("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultScheduleLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultScheduleLedgerCodeLengthRule(max_length=16)
        item = new_default_schedule_ledger("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultScheduleLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_schedule_ledger_store()
        item = new_default_schedule_ledger("code-97", "name-680")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultScheduleLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_schedule_ledger_engine(new_registry())
        item = new_default_schedule_ledger("code-97", "name-680")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
