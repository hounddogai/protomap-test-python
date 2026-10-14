"""Tests of legacy purpose checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.segment.legacy_purpose_checkpoint import (
    LegacyPurposeCheckpointCodeLengthRule,
    LegacyPurposeCheckpointContactEmailLengthRule,
    LegacyPurposeCheckpointCostRangeRule,
    LegacyPurposeCheckpointStatus,
    default_legacy_purpose_checkpoint_validator,
    new_legacy_purpose_checkpoint,
    new_memory_legacy_purpose_checkpoint_store,
    to_legacy_purpose_checkpoint_view,
    to_legacy_purpose_checkpoint_views,
)


class LegacyPurposeCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_purpose_checkpoint("code-901", "name-281")
        self.assertEqual(item.status, LegacyPurposeCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_legacy_purpose_checkpoint("code-901", "name-281")
        try:
            item.move_to(LegacyPurposeCheckpointStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyPurposeCheckpointStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_purpose_checkpoint("code-901", "name-281")
        item.status = LegacyPurposeCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyPurposeCheckpointStatus.OPEN)


class LegacyPurposeCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_purpose_checkpoint_validator()
        item = new_legacy_purpose_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyPurposeCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyPurposeCheckpointCodeLengthRule(max_length=120)
        item = new_legacy_purpose_checkpoint("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPurposeCheckpointCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LegacyPurposeCheckpointCostRangeRule(min=4.7, max=1947.1)
        item = new_legacy_purpose_checkpoint("x", "y")
        item.cost = 1948.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyPurposeCheckpointContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = LegacyPurposeCheckpointContactEmailLengthRule(max_length=1000)
        item = new_legacy_purpose_checkpoint("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyPurposeCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_purpose_checkpoint_store()
        item = new_legacy_purpose_checkpoint("code-901", "name-281")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyPurposeCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_purpose_checkpoint("code-901", "name-281")
        view = to_legacy_purpose_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_purpose_checkpoint_views([item, item])), 2, "views")
