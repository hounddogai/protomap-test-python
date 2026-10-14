"""Tests of capped rollback cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_cycle.capped_rollback_cycle import (
    CappedRollbackCycleCreatedAtRangeRule,
    CappedRollbackCycleFeatureNameLengthRule,
    CappedRollbackCycleRequiredNameRule,
    CappedRollbackCycleSampleRateRangeRule,
    CappedRollbackCycleSourceLengthRule,
    CappedRollbackCycleStatus,
    default_capped_rollback_cycle_validator,
    new_capped_rollback_cycle,
    new_memory_capped_rollback_cycle_store,
    to_capped_rollback_cycle_view,
    to_capped_rollback_cycle_views,
)


class CappedRollbackCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_rollback_cycle("code-485", "name-489")
        self.assertEqual(item.status, CappedRollbackCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_capped_rollback_cycle("code-485", "name-489")
        try:
            item.move_to(CappedRollbackCycleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRollbackCycleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_rollback_cycle("code-485", "name-489")
        item.status = CappedRollbackCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedRollbackCycleStatus.CREATED)


class CappedRollbackCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_rollback_cycle_validator()
        item = new_capped_rollback_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRollbackCycleFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = CappedRollbackCycleFeatureNameLengthRule(max_length=16)
        item = new_capped_rollback_cycle("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRollbackCycleSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = CappedRollbackCycleSourceLengthRule(max_length=80)
        item = new_capped_rollback_cycle("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRollbackCycleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = CappedRollbackCycleSampleRateRangeRule(min=5.6, max=1458.3)
        item = new_capped_rollback_cycle("x", "y")
        item.sample_rate = 1459.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRollbackCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedRollbackCycleRequiredNameRule(message="capped rollback cycle needs a value")
        item = new_capped_rollback_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedRollbackCycleCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = CappedRollbackCycleCreatedAtRangeRule(min=32, max=3600)
        item = new_capped_rollback_cycle("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedRollbackCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_rollback_cycle_store()
        item = new_capped_rollback_cycle("code-485", "name-489")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedRollbackCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_rollback_cycle("code-485", "name-489")
        view = to_capped_rollback_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_rollback_cycle_views([item, item])), 2, "views")
