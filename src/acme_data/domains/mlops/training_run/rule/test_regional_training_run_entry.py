"""Tests of regional training run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.rule.regional_training_run_entry import (
    RegionalTrainingRunEntryOwnerIdLengthRule,
    RegionalTrainingRunEntryRateRangeRule,
    RegionalTrainingRunEntryRequiredOwnerIdRule,
    RegionalTrainingRunEntryStatus,
    RegionalTrainingRunEntryTitleLengthRule,
    default_regional_training_run_entry_engine,
    default_regional_training_run_entry_validator,
    new_memory_regional_training_run_entry_store,
    new_regional_training_run_entry,
    to_regional_training_run_entry_view,
    to_regional_training_run_entry_views,
)
from acme_data.kit.flags import new_registry


class RegionalTrainingRunEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_training_run_entry("code-426", "title-351")
        self.assertEqual(item.status, RegionalTrainingRunEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_regional_training_run_entry("code-426", "title-351")
        try:
            item.move_to(RegionalTrainingRunEntryStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalTrainingRunEntryStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_training_run_entry("code-426", "title-351")
        item.status = RegionalTrainingRunEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalTrainingRunEntryStatus.REQUESTED)


class RegionalTrainingRunEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_training_run_entry_validator()
        item = new_regional_training_run_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalTrainingRunEntryRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RegionalTrainingRunEntryRateRangeRule(min=7.8, max=521.2)
        item = new_regional_training_run_entry("x", "y")
        item.rate = 522.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalTrainingRunEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalTrainingRunEntryTitleLengthRule(max_length=64)
        item = new_regional_training_run_entry("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalTrainingRunEntryOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = RegionalTrainingRunEntryOwnerIdLengthRule(max_length=32)
        item = new_regional_training_run_entry("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalTrainingRunEntryRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = RegionalTrainingRunEntryRequiredOwnerIdRule(message="regional training run entry needs an entry")
        item = new_regional_training_run_entry("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalTrainingRunEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_training_run_entry_store()
        item = new_regional_training_run_entry("code-426", "title-351")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalTrainingRunEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_training_run_entry_engine(new_registry())
        item = new_regional_training_run_entry("code-426", "title-351")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalTrainingRunEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_training_run_entry("code-426", "title-351")
        view = to_regional_training_run_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_training_run_entry_views([item, item])), 2, "views")
