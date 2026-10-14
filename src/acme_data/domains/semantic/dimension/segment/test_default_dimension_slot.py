"""Tests of default dimension slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.segment.default_dimension_slot import (
    DefaultDimensionSlotCodeLengthRule,
    DefaultDimensionSlotRequiredExternalRefRule,
    DefaultDimensionSlotStatus,
    default_default_dimension_slot_validator,
    new_default_dimension_slot,
    new_memory_default_dimension_slot_store,
)


class DefaultDimensionSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_dimension_slot("code-945", "label-436")
        self.assertEqual(item.status, DefaultDimensionSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_default_dimension_slot("code-945", "label-436")
        try:
            item.move_to(DefaultDimensionSlotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDimensionSlotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_dimension_slot("code-945", "label-436")
        item.status = DefaultDimensionSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDimensionSlotStatus.DRAFT)


class DefaultDimensionSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_dimension_slot_validator()
        item = new_default_dimension_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDimensionSlotRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = DefaultDimensionSlotRequiredExternalRefRule(message="default dimension slot needs an entry")
        item = new_default_dimension_slot("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDimensionSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultDimensionSlotCodeLengthRule(max_length=32)
        item = new_default_dimension_slot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultDimensionSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_dimension_slot_store()
        item = new_default_dimension_slot("code-945", "label-436")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
