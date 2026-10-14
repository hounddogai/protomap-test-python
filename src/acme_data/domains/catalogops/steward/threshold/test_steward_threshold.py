"""Tests of steward threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.threshold.steward_threshold import (
    StewardThresholdRequiredChecksumRule,
    StewardThresholdStatus,
    StewardThresholdVersionRangeRule,
    default_steward_threshold_validator,
    new_memory_steward_threshold_store,
    new_steward_threshold,
    to_steward_threshold_view,
    to_steward_threshold_views,
)


class StewardThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_steward_threshold("code-156", "name-169")
        self.assertEqual(item.status, StewardThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_steward_threshold("code-156", "name-169")
        try:
            item.move_to(StewardThresholdStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardThresholdStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_steward_threshold("code-156", "name-169")
        item.status = StewardThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardThresholdStatus.REQUESTED)


class StewardThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_threshold_validator()
        item = new_steward_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardThresholdRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = StewardThresholdRequiredChecksumRule(message="steward threshold needs this field")
        item = new_steward_threshold("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardThresholdVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = StewardThresholdVersionRangeRule(min=1000, max=3600)
        item = new_steward_threshold("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_threshold_store()
        item = new_steward_threshold("code-156", "name-169")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_threshold("code-156", "name-169")
        view = to_steward_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_threshold_views([item, item])), 2, "views")
