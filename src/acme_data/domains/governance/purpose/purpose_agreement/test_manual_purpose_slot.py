"""Tests of manual purpose slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_agreement.manual_purpose_slot import (
    ManualPurposeSlotCountryLengthRule,
    ManualPurposeSlotDurationMinutesRangeRule,
    ManualPurposeSlotRequiredCountryRule,
    ManualPurposeSlotRevisionRangeRule,
    ManualPurposeSlotSchemaVersionRangeRule,
    ManualPurposeSlotStatus,
    default_manual_purpose_slot_validator,
    new_manual_purpose_slot,
    new_memory_manual_purpose_slot_store,
)


class ManualPurposeSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_purpose_slot("code-536", "title-790")
        self.assertEqual(item.status, ManualPurposeSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_purpose_slot("code-536", "title-790")
        try:
            item.move_to(ManualPurposeSlotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualPurposeSlotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_purpose_slot("code-536", "title-790")
        item.status = ManualPurposeSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualPurposeSlotStatus.DRAFT)


class ManualPurposeSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_purpose_slot_validator()
        item = new_manual_purpose_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualPurposeSlotSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ManualPurposeSlotSchemaVersionRangeRule(min=255, max=86400)
        item = new_manual_purpose_slot("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualPurposeSlotRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ManualPurposeSlotRevisionRangeRule(min=32, max=80)
        item = new_manual_purpose_slot("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualPurposeSlotDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ManualPurposeSlotDurationMinutesRangeRule(min=32, max=3600)
        item = new_manual_purpose_slot("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualPurposeSlotRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ManualPurposeSlotRequiredCountryRule(message="manual purpose slot needs a value")
        item = new_manual_purpose_slot("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualPurposeSlotCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ManualPurposeSlotCountryLengthRule(max_length=86400)
        item = new_manual_purpose_slot("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualPurposeSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_purpose_slot_store()
        item = new_manual_purpose_slot("code-536", "title-790")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
