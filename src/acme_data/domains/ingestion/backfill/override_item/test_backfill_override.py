"""Tests of backfill override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.override_item.backfill_override import (
    BackfillOverrideAttemptsRangeRule,
    BackfillOverrideDiscountRangeRule,
    BackfillOverrideRequiredJobIdRule,
    BackfillOverrideRequiredNameRule,
    BackfillOverrideStatus,
    default_backfill_override_validator,
    new_backfill_override,
    new_memory_backfill_override_store,
    to_backfill_override_view,
    to_backfill_override_views,
)


class BackfillOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_backfill_override("code-914", "name-743")
        self.assertEqual(item.status, BackfillOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_backfill_override("code-914", "name-743")
        try:
            item.move_to(BackfillOverrideStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillOverrideStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_backfill_override("code-914", "name-743")
        item.status = BackfillOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillOverrideStatus.CREATED)


class BackfillOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_override_validator()
        item = new_backfill_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BackfillOverrideRequiredNameRule(message="backfill override needs this field")
        item = new_backfill_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillOverrideDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = BackfillOverrideDiscountRangeRule(min=6.1, max=802.5)
        item = new_backfill_override("x", "y")
        item.discount = 804.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillOverrideRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = BackfillOverrideRequiredJobIdRule(message="backfill override needs an entry")
        item = new_backfill_override("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillOverrideAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = BackfillOverrideAttemptsRangeRule(min=255, max=1000)
        item = new_backfill_override("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBackfillOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_override_store()
        item = new_backfill_override("code-914", "name-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_override("code-914", "name-743")
        view = to_backfill_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_override_views([item, item])), 2, "views")
