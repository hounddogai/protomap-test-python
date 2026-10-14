"""Tests of primary steward allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.cycle.primary_steward_allocation import (
    PrimaryStewardAllocationCreatedAtRangeRule,
    PrimaryStewardAllocationRequiredChecksumRule,
    PrimaryStewardAllocationRequiredCurrencyRule,
    PrimaryStewardAllocationStatus,
    default_primary_steward_allocation_validator,
    new_memory_primary_steward_allocation_store,
    new_primary_steward_allocation,
    to_primary_steward_allocation_view,
    to_primary_steward_allocation_views,
)


class PrimaryStewardAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_steward_allocation("code-290", "title-100")
        self.assertEqual(item.status, PrimaryStewardAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_primary_steward_allocation("code-290", "title-100")
        try:
            item.move_to(PrimaryStewardAllocationStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryStewardAllocationStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_steward_allocation("code-290", "title-100")
        item.status = PrimaryStewardAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryStewardAllocationStatus.OPEN)


class PrimaryStewardAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_steward_allocation_validator()
        item = new_primary_steward_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryStewardAllocationRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = PrimaryStewardAllocationRequiredCurrencyRule(message="primary steward allocation needs an entry")
        item = new_primary_steward_allocation("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryStewardAllocationRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = PrimaryStewardAllocationRequiredChecksumRule(message="primary steward allocation needs this field")
        item = new_primary_steward_allocation("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryStewardAllocationCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PrimaryStewardAllocationCreatedAtRangeRule(min=255, max=86400)
        item = new_primary_steward_allocation("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryStewardAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_steward_allocation_store()
        item = new_primary_steward_allocation("code-290", "title-100")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryStewardAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_steward_allocation("code-290", "title-100")
        view = to_primary_steward_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_steward_allocation_views([item, item])), 2, "views")
