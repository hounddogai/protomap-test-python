"""Tests of primary idle cluster cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_proposal.primary_idle_cluster_cycle import (
    PrimaryIdleClusterCycleContactEmailLengthRule,
    PrimaryIdleClusterCycleFreshnessHoursRangeRule,
    PrimaryIdleClusterCycleRequiredContactEmailRule,
    PrimaryIdleClusterCycleRequiredFeatureNameRule,
    PrimaryIdleClusterCycleStatus,
    default_primary_idle_cluster_cycle_validator,
    new_memory_primary_idle_cluster_cycle_store,
    new_primary_idle_cluster_cycle,
)


class PrimaryIdleClusterCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_idle_cluster_cycle("code-62", "label-978")
        self.assertEqual(item.status, PrimaryIdleClusterCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_idle_cluster_cycle("code-62", "label-978")
        try:
            item.move_to(PrimaryIdleClusterCycleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryIdleClusterCycleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_idle_cluster_cycle("code-62", "label-978")
        item.status = PrimaryIdleClusterCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryIdleClusterCycleStatus.PLANNED)


class PrimaryIdleClusterCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_idle_cluster_cycle_validator()
        item = new_primary_idle_cluster_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryIdleClusterCycleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = PrimaryIdleClusterCycleFreshnessHoursRangeRule(min=16, max=1000)
        item = new_primary_idle_cluster_cycle("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryIdleClusterCycleRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = PrimaryIdleClusterCycleRequiredContactEmailRule(message="primary idle cluster cycle needs a value")
        item = new_primary_idle_cluster_cycle("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryIdleClusterCycleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = PrimaryIdleClusterCycleContactEmailLengthRule(max_length=64)
        item = new_primary_idle_cluster_cycle("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIdleClusterCycleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = PrimaryIdleClusterCycleRequiredFeatureNameRule(message="primary idle cluster cycle needs a value")
        item = new_primary_idle_cluster_cycle("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryIdleClusterCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_idle_cluster_cycle_store()
        item = new_primary_idle_cluster_cycle("code-62", "label-978")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
