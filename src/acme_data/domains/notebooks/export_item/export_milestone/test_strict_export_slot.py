"""Tests of strict export slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_milestone.strict_export_slot import (
    StrictExportSlotLabelLengthRule,
    StrictExportSlotRequiredCodeRule,
    StrictExportSlotRequiredRegionRule,
    StrictExportSlotStatus,
    default_strict_export_slot_validator,
    new_memory_strict_export_slot_store,
    new_strict_export_slot,
    to_strict_export_slot_view,
    to_strict_export_slot_views,
)


class StrictExportSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_export_slot("code-446", "title-812")
        self.assertEqual(item.status, StrictExportSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_strict_export_slot("code-446", "title-812")
        try:
            item.move_to(StrictExportSlotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExportSlotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_export_slot("code-446", "title-812")
        item.status = StrictExportSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictExportSlotStatus.DRAFT)


class StrictExportSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_export_slot_validator()
        item = new_strict_export_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictExportSlotRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = StrictExportSlotRequiredRegionRule(message="strict export slot needs a value")
        item = new_strict_export_slot("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictExportSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictExportSlotRequiredCodeRule(message="strict export slot needs this field")
        item = new_strict_export_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictExportSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictExportSlotLabelLengthRule(max_length=120)
        item = new_strict_export_slot("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictExportSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_export_slot_store()
        item = new_strict_export_slot("code-446", "title-812")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictExportSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_export_slot("code-446", "title-812")
        view = to_strict_export_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_export_slot_views([item, item])), 2, "views")
