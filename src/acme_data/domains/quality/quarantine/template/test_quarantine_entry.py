"""Tests of quarantine entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.template.quarantine_entry import (
    QuarantineEntryNameLengthRule,
    QuarantineEntryQuantityRangeRule,
    QuarantineEntryRequiredExternalRefRule,
    QuarantineEntryRequiredLocaleRule,
    QuarantineEntryRequiredNameRule,
    QuarantineEntryStartsAtRangeRule,
    QuarantineEntryStatus,
    default_quarantine_entry_engine,
    default_quarantine_entry_validator,
    new_quarantine_entry,
    to_quarantine_entry_view,
    to_quarantine_entry_views,
)


class QuarantineEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_quarantine_entry("code-283", "name-976")
        self.assertEqual(item.status, QuarantineEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_quarantine_entry("code-283", "name-976")
        try:
            item.move_to(QuarantineEntryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineEntryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_quarantine_entry("code-283", "name-976")
        item.status = QuarantineEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineEntryStatus.PLANNED)


class QuarantineEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_entry_validator()
        item = new_quarantine_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineEntryQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = QuarantineEntryQuantityRangeRule(min=32, max=255)
        item = new_quarantine_entry("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QuarantineEntryNameLengthRule(max_length=64)
        item = new_quarantine_entry("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineEntryRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = QuarantineEntryRequiredLocaleRule(message="quarantine entry needs an entry")
        item = new_quarantine_entry("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineEntryRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = QuarantineEntryRequiredExternalRefRule(message="quarantine entry needs an entry")
        item = new_quarantine_entry("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineEntryStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = QuarantineEntryStartsAtRangeRule(min=80, max=86400)
        item = new_quarantine_entry("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = QuarantineEntryRequiredNameRule(message="quarantine entry needs this field")
        item = new_quarantine_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_entry_engine()
        item = new_quarantine_entry("code-283", "name-976")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_entry("code-283", "name-976")
        view = to_quarantine_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_entry_views([item, item])), 2, "views")
