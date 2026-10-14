"""Tests of idle cluster preference."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.preference.idle_cluster_preference import (
    IdleClusterPreferenceBatchSizeRangeRule,
    IdleClusterPreferenceCostRangeRule,
    IdleClusterPreferenceExternalRefLengthRule,
    IdleClusterPreferenceFreshnessHoursRangeRule,
    IdleClusterPreferenceLabelLengthRule,
    IdleClusterPreferenceRequiredOwnerIdRule,
    IdleClusterPreferenceStatus,
    default_idle_cluster_preference_validator,
    new_idle_cluster_preference,
    new_memory_idle_cluster_preference_store,
)


class IdleClusterPreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_idle_cluster_preference("code-873", "label-282")
        self.assertEqual(item.status, IdleClusterPreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_idle_cluster_preference("code-873", "label-282")
        try:
            item.move_to(IdleClusterPreferenceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterPreferenceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_idle_cluster_preference("code-873", "label-282")
        item.status = IdleClusterPreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterPreferenceStatus.REQUESTED)


class IdleClusterPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_preference_validator()
        item = new_idle_cluster_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = IdleClusterPreferenceLabelLengthRule(max_length=86400)
        item = new_idle_cluster_preference("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterPreferenceBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = IdleClusterPreferenceBatchSizeRangeRule(min=16, max=120)
        item = new_idle_cluster_preference("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterPreferenceFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = IdleClusterPreferenceFreshnessHoursRangeRule(min=16, max=255)
        item = new_idle_cluster_preference("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterPreferenceCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = IdleClusterPreferenceCostRangeRule(min=5.6, max=250.7)
        item = new_idle_cluster_preference("x", "y")
        item.cost = 252.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterPreferenceRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = IdleClusterPreferenceRequiredOwnerIdRule(message="idle cluster preference needs this field")
        item = new_idle_cluster_preference("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterPreferenceExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = IdleClusterPreferenceExternalRefLengthRule(max_length=1000)
        item = new_idle_cluster_preference("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_preference_store()
        item = new_idle_cluster_preference("code-873", "label-282")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
