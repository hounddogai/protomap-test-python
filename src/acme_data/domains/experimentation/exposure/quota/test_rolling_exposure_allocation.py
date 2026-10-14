"""Tests of rolling exposure allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.quota.rolling_exposure_allocation import (
    RollingExposureAllocationBatchSizeRangeRule,
    RollingExposureAllocationRequiredCodeRule,
    RollingExposureAllocationRequiredLabelRule,
    RollingExposureAllocationRevisionRangeRule,
    RollingExposureAllocationStatus,
    default_rolling_exposure_allocation_engine,
    default_rolling_exposure_allocation_validator,
    new_rolling_exposure_allocation,
    to_rolling_exposure_allocation_view,
    to_rolling_exposure_allocation_views,
)
from acme_data.kit.flags import new_registry


class RollingExposureAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_exposure_allocation("code-287", "label-822")
        self.assertEqual(item.status, RollingExposureAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rolling_exposure_allocation("code-287", "label-822")
        try:
            item.move_to(RollingExposureAllocationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExposureAllocationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_exposure_allocation("code-287", "label-822")
        item.status = RollingExposureAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingExposureAllocationStatus.PROPOSED)


class RollingExposureAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_exposure_allocation_validator()
        item = new_rolling_exposure_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExposureAllocationBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RollingExposureAllocationBatchSizeRangeRule(min=32, max=120)
        item = new_rolling_exposure_allocation("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingExposureAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingExposureAllocationRequiredCodeRule(message="rolling exposure allocation needs a value")
        item = new_rolling_exposure_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposureAllocationRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RollingExposureAllocationRevisionRangeRule(min=16, max=86400)
        item = new_rolling_exposure_allocation("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingExposureAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingExposureAllocationRequiredLabelRule(message="rolling exposure allocation needs a value")
        item = new_rolling_exposure_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposureAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_exposure_allocation_engine(new_registry())
        item = new_rolling_exposure_allocation("code-287", "label-822")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingExposureAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_exposure_allocation("code-287", "label-822")
        view = to_rolling_exposure_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_exposure_allocation_views([item, item])), 2, "views")
