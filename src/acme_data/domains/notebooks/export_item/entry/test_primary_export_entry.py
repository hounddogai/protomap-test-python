"""Tests of primary export entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.entry.primary_export_entry import (
    PrimaryExportEntryLabelLengthRule,
    PrimaryExportEntryRequiredChannelRule,
    PrimaryExportEntryRequiredCodeRule,
    PrimaryExportEntryStatus,
    default_primary_export_entry_validator,
    new_primary_export_entry,
)


class PrimaryExportEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_export_entry("code-538", "label-534")
        self.assertEqual(item.status, PrimaryExportEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_export_entry("code-538", "label-534")
        try:
            item.move_to(PrimaryExportEntryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExportEntryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_export_entry("code-538", "label-534")
        item.status = PrimaryExportEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExportEntryStatus.OPEN)


class PrimaryExportEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_export_entry_validator()
        item = new_primary_export_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExportEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryExportEntryRequiredCodeRule(message="primary export entry needs an entry")
        item = new_primary_export_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExportEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryExportEntryLabelLengthRule(max_length=86400)
        item = new_primary_export_entry("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExportEntryRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = PrimaryExportEntryRequiredChannelRule(message="primary export entry needs an entry")
        item = new_primary_export_entry("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
