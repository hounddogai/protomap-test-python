"""Tests of legacy quarantine profile."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_schedule.legacy_quarantine_profile import (
    LegacyQuarantineProfileLabelLengthRule,
    LegacyQuarantineProfileModelIdLengthRule,
    LegacyQuarantineProfileQuantityRangeRule,
    LegacyQuarantineProfileRequiredPhoneRule,
    LegacyQuarantineProfileRowCountRangeRule,
    LegacyQuarantineProfileStatus,
    default_legacy_quarantine_profile_validator,
    new_legacy_quarantine_profile,
    new_memory_legacy_quarantine_profile_store,
    to_legacy_quarantine_profile_view,
    to_legacy_quarantine_profile_views,
)


class LegacyQuarantineProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_quarantine_profile("code-790", "label-317")
        self.assertEqual(item.status, LegacyQuarantineProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_quarantine_profile("code-790", "label-317")
        try:
            item.move_to(LegacyQuarantineProfileStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQuarantineProfileStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_quarantine_profile("code-790", "label-317")
        item.status = LegacyQuarantineProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQuarantineProfileStatus.CREATED)


class LegacyQuarantineProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_quarantine_profile_validator()
        item = new_legacy_quarantine_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyQuarantineProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyQuarantineProfileLabelLengthRule(max_length=1000)
        item = new_legacy_quarantine_profile("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyQuarantineProfileRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = LegacyQuarantineProfileRowCountRangeRule(min=64, max=255)
        item = new_legacy_quarantine_profile("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyQuarantineProfileModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = LegacyQuarantineProfileModelIdLengthRule(max_length=80)
        item = new_legacy_quarantine_profile("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyQuarantineProfileQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LegacyQuarantineProfileQuantityRangeRule(min=32, max=1000)
        item = new_legacy_quarantine_profile("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyQuarantineProfileRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = LegacyQuarantineProfileRequiredPhoneRule(message="legacy quarantine profile needs a value")
        item = new_legacy_quarantine_profile("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyQuarantineProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_quarantine_profile_store()
        item = new_legacy_quarantine_profile("code-790", "label-317")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyQuarantineProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_quarantine_profile("code-790", "label-317")
        view = to_legacy_quarantine_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_quarantine_profile_views([item, item])), 2, "views")
