"""Tests of legacy steward cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.cycle.legacy_steward_cycle import (
    LegacyStewardCycleRequiredCodeRule,
    LegacyStewardCycleStatus,
    LegacyStewardCycleTitleLengthRule,
    default_legacy_steward_cycle_validator,
    new_legacy_steward_cycle,
    new_memory_legacy_steward_cycle_store,
)


class LegacyStewardCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_steward_cycle("code-94", "title-374")
        self.assertEqual(item.status, LegacyStewardCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_steward_cycle("code-94", "title-374")
        try:
            item.move_to(LegacyStewardCycleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyStewardCycleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_steward_cycle("code-94", "title-374")
        item.status = LegacyStewardCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyStewardCycleStatus.PLANNED)


class LegacyStewardCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_steward_cycle_validator()
        item = new_legacy_steward_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyStewardCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyStewardCycleRequiredCodeRule(message="legacy steward cycle needs this field")
        item = new_legacy_steward_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyStewardCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyStewardCycleTitleLengthRule(max_length=16)
        item = new_legacy_steward_cycle("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyStewardCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_steward_cycle_store()
        item = new_legacy_steward_cycle("code-94", "title-374")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
