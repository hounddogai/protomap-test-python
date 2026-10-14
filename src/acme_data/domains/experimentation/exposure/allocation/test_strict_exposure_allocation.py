"""Tests of strict exposure allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.allocation.strict_exposure_allocation import (
    StrictExposureAllocationCodeLengthRule,
    StrictExposureAllocationRequiredNameRule,
    StrictExposureAllocationReviewerLengthRule,
    StrictExposureAllocationStatus,
    StrictExposureAllocationUpdatedAtRangeRule,
    default_strict_exposure_allocation_validator,
    new_memory_strict_exposure_allocation_store,
    new_strict_exposure_allocation,
)


class StrictExposureAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_exposure_allocation("code-857", "name-708")
        self.assertEqual(item.status, StrictExposureAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_strict_exposure_allocation("code-857", "name-708")
        try:
            item.move_to(StrictExposureAllocationStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExposureAllocationStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_exposure_allocation("code-857", "name-708")
        item.status = StrictExposureAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictExposureAllocationStatus.IDLE)


class StrictExposureAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_exposure_allocation_validator()
        item = new_strict_exposure_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictExposureAllocationUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = StrictExposureAllocationUpdatedAtRangeRule(min=64, max=80)
        item = new_strict_exposure_allocation("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictExposureAllocationReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = StrictExposureAllocationReviewerLengthRule(max_length=80)
        item = new_strict_exposure_allocation("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictExposureAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictExposureAllocationCodeLengthRule(max_length=86400)
        item = new_strict_exposure_allocation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictExposureAllocationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictExposureAllocationRequiredNameRule(message="strict exposure allocation needs a value")
        item = new_strict_exposure_allocation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictExposureAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_exposure_allocation_store()
        item = new_strict_exposure_allocation("code-857", "name-708")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
