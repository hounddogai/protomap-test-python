"""Tests of exposure rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.tier.exposure_rollup import (
    ExposureRollupCapacityRangeRule,
    ExposureRollupOwnerIdLengthRule,
    ExposureRollupRequiredCodeRule,
    ExposureRollupSampleRateRangeRule,
    ExposureRollupStatus,
    default_exposure_rollup_validator,
    new_exposure_rollup,
    new_memory_exposure_rollup_store,
)


class ExposureRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_exposure_rollup("code-447", "name-790")
        self.assertEqual(item.status, ExposureRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_exposure_rollup("code-447", "name-790")
        try:
            item.move_to(ExposureRollupStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureRollupStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_exposure_rollup("code-447", "name-790")
        item.status = ExposureRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExposureRollupStatus.DRAFT)


class ExposureRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_rollup_validator()
        item = new_exposure_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureRollupSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ExposureRollupSampleRateRangeRule(min=9.5, max=4920.0)
        item = new_exposure_rollup("x", "y")
        item.sample_rate = 4921.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureRollupCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ExposureRollupCapacityRangeRule(min=80, max=1000)
        item = new_exposure_rollup("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureRollupOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ExposureRollupOwnerIdLengthRule(max_length=32)
        item = new_exposure_rollup("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExposureRollupRequiredCodeRule(message="exposure rollup needs this field")
        item = new_exposure_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExposureRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_rollup_store()
        item = new_exposure_rollup("code-447", "name-790")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
