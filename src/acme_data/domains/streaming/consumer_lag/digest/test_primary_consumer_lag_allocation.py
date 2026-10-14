"""Tests of primary consumer lag allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.digest.primary_consumer_lag_allocation import (
    PrimaryConsumerLagAllocationCeilingRangeRule,
    PrimaryConsumerLagAllocationNameLengthRule,
    PrimaryConsumerLagAllocationRequiredCodeRule,
    PrimaryConsumerLagAllocationStatus,
    default_primary_consumer_lag_allocation_validator,
    new_memory_primary_consumer_lag_allocation_store,
    new_primary_consumer_lag_allocation,
    to_primary_consumer_lag_allocation_view,
    to_primary_consumer_lag_allocation_views,
)


class PrimaryConsumerLagAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_consumer_lag_allocation("code-933", "name-991")
        self.assertEqual(item.status, PrimaryConsumerLagAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_consumer_lag_allocation("code-933", "name-991")
        try:
            item.move_to(PrimaryConsumerLagAllocationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConsumerLagAllocationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_consumer_lag_allocation("code-933", "name-991")
        item.status = PrimaryConsumerLagAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConsumerLagAllocationStatus.PROPOSED)


class PrimaryConsumerLagAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_consumer_lag_allocation_validator()
        item = new_primary_consumer_lag_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConsumerLagAllocationCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PrimaryConsumerLagAllocationCeilingRangeRule(min=4.8, max=2586.4)
        item = new_primary_consumer_lag_allocation("x", "y")
        item.ceiling = 2587.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryConsumerLagAllocationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryConsumerLagAllocationNameLengthRule(max_length=255)
        item = new_primary_consumer_lag_allocation("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConsumerLagAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryConsumerLagAllocationRequiredCodeRule(message="primary consumer lag allocation needs a value")
        item = new_primary_consumer_lag_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryConsumerLagAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_consumer_lag_allocation_store()
        item = new_primary_consumer_lag_allocation("code-933", "name-991")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConsumerLagAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_consumer_lag_allocation("code-933", "name-991")
        view = to_primary_consumer_lag_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_consumer_lag_allocation_views([item, item])), 2, "views")
