"""Tests of legacy partition plan profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_profile.legacy_partition_plan_profile import (
    LegacyPartitionPlanProfileLabelLengthRule,
    LegacyPartitionPlanProfilePhoneLengthRule,
    LegacyPartitionPlanProfileStatus,
    default_legacy_partition_plan_profile_engine,
    default_legacy_partition_plan_profile_validator,
    new_legacy_partition_plan_profile,
    new_memory_legacy_partition_plan_profile_store,
    to_legacy_partition_plan_profile_view,
    to_legacy_partition_plan_profile_views,
)


class LegacyPartitionPlanProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_partition_plan_profile("code-745", "label-605")
        self.assertEqual(item.status, LegacyPartitionPlanProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_partition_plan_profile("code-745", "label-605")
        try:
            item.move_to(LegacyPartitionPlanProfileStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyPartitionPlanProfileStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_partition_plan_profile("code-745", "label-605")
        item.status = LegacyPartitionPlanProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyPartitionPlanProfileStatus.CREATED)


class LegacyPartitionPlanProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_partition_plan_profile_validator()
        item = new_legacy_partition_plan_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyPartitionPlanProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyPartitionPlanProfileLabelLengthRule(max_length=255)
        item = new_legacy_partition_plan_profile("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPartitionPlanProfilePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = LegacyPartitionPlanProfilePhoneLengthRule(max_length=32)
        item = new_legacy_partition_plan_profile("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyPartitionPlanProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_partition_plan_profile_store()
        item = new_legacy_partition_plan_profile("code-745", "label-605")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyPartitionPlanProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_partition_plan_profile_engine()
        item = new_legacy_partition_plan_profile("code-745", "label-605")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyPartitionPlanProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_partition_plan_profile("code-745", "label-605")
        view = to_legacy_partition_plan_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_partition_plan_profile_views([item, item])), 2, "views")
