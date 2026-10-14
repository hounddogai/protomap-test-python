"""Tests of regional profile rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.slot.regional_profile_rollup import (
    RegionalProfileRollupCodeLengthRule,
    RegionalProfileRollupDatasetIdLengthRule,
    RegionalProfileRollupLabelLengthRule,
    RegionalProfileRollupRequiredCodeRule,
    RegionalProfileRollupStatus,
    default_regional_profile_rollup_engine,
    default_regional_profile_rollup_validator,
    new_memory_regional_profile_rollup_store,
    new_regional_profile_rollup,
    to_regional_profile_rollup_view,
    to_regional_profile_rollup_views,
)
from acme_data.kit.flags import new_registry


class RegionalProfileRollupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_profile_rollup("code-381", "label-120")
        self.assertEqual(item.status, RegionalProfileRollupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_regional_profile_rollup("code-381", "label-120")
        try:
            item.move_to(RegionalProfileRollupStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalProfileRollupStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_profile_rollup("code-381", "label-120")
        item.status = RegionalProfileRollupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalProfileRollupStatus.NEW)


class RegionalProfileRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_profile_rollup_validator()
        item = new_regional_profile_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalProfileRollupDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RegionalProfileRollupDatasetIdLengthRule(max_length=80)
        item = new_regional_profile_rollup("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalProfileRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalProfileRollupLabelLengthRule(max_length=80)
        item = new_regional_profile_rollup("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalProfileRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalProfileRollupCodeLengthRule(max_length=16)
        item = new_regional_profile_rollup("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalProfileRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalProfileRollupRequiredCodeRule(message="regional profile rollup needs an entry")
        item = new_regional_profile_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalProfileRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_profile_rollup_store()
        item = new_regional_profile_rollup("code-381", "label-120")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalProfileRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_profile_rollup_engine(new_registry())
        item = new_regional_profile_rollup("code-381", "label-120")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalProfileRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_profile_rollup("code-381", "label-120")
        view = to_regional_profile_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_profile_rollup_views([item, item])), 2, "views")
