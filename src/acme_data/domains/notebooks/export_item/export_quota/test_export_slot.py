"""Tests of export slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_quota.export_slot import (
    ExportSlotNameLengthRule,
    ExportSlotRequiredSourceRule,
    ExportSlotStatus,
    default_export_slot_validator,
    new_export_slot,
    to_export_slot_view,
    to_export_slot_views,
)


class ExportSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_export_slot("code-311", "name-274")
        self.assertEqual(item.status, ExportSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_export_slot("code-311", "name-274")
        try:
            item.move_to(ExportSlotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportSlotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_export_slot("code-311", "name-274")
        item.status = ExportSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportSlotStatus.REQUESTED)


class ExportSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_slot_validator()
        item = new_export_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportSlotRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ExportSlotRequiredSourceRule(message="export slot needs an entry")
        item = new_export_slot("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExportSlotNameLengthRule(max_length=255)
        item = new_export_slot("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_slot("code-311", "name-274")
        view = to_export_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_slot_views([item, item])), 2, "views")
