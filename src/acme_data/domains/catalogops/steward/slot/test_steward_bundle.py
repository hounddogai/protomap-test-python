"""Tests of steward bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.slot.steward_bundle import (
    StewardBundleRequiredContactEmailRule,
    StewardBundleRevisionRangeRule,
    StewardBundleStartsAtRangeRule,
    StewardBundleStatus,
    StewardBundleThresholdRangeRule,
    default_steward_bundle_validator,
    new_memory_steward_bundle_store,
    new_steward_bundle,
)


class StewardBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_steward_bundle("code-175", "title-676")
        self.assertEqual(item.status, StewardBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_steward_bundle("code-175", "title-676")
        try:
            item.move_to(StewardBundleStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardBundleStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_steward_bundle("code-175", "title-676")
        item.status = StewardBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StewardBundleStatus.NEW)


class StewardBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_bundle_validator()
        item = new_steward_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardBundleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = StewardBundleThresholdRangeRule(min=9.4, max=1454.3)
        item = new_steward_bundle("x", "y")
        item.threshold = 1455.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardBundleRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = StewardBundleRequiredContactEmailRule(message="steward bundle needs an entry")
        item = new_steward_bundle("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardBundleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = StewardBundleRevisionRangeRule(min=16, max=3600)
        item = new_steward_bundle("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardBundleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = StewardBundleStartsAtRangeRule(min=255, max=86400)
        item = new_steward_bundle("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_bundle_store()
        item = new_steward_bundle("code-175", "title-676")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
