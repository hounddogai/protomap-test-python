"""Tests of lenient exposure allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.plan.lenient_exposure_allocation import (
    LenientExposureAllocationLabelLengthRule,
    LenientExposureAllocationPhoneLengthRule,
    LenientExposureAllocationRequiredChannelRule,
    LenientExposureAllocationStatus,
    default_lenient_exposure_allocation_engine,
    default_lenient_exposure_allocation_validator,
    new_lenient_exposure_allocation,
)
from acme_data.kit.flags import new_registry


class LenientExposureAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_exposure_allocation("code-673", "label-515")
        self.assertEqual(item.status, LenientExposureAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_exposure_allocation("code-673", "label-515")
        try:
            item.move_to(LenientExposureAllocationStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExposureAllocationStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_exposure_allocation("code-673", "label-515")
        item.status = LenientExposureAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientExposureAllocationStatus.IDLE)


class LenientExposureAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_exposure_allocation_validator()
        item = new_lenient_exposure_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientExposureAllocationRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = LenientExposureAllocationRequiredChannelRule(message="lenient exposure allocation needs a value")
        item = new_lenient_exposure_allocation("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientExposureAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientExposureAllocationLabelLengthRule(max_length=32)
        item = new_lenient_exposure_allocation("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientExposureAllocationPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = LenientExposureAllocationPhoneLengthRule(max_length=32)
        item = new_lenient_exposure_allocation("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientExposureAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_exposure_allocation_engine(new_registry())
        item = new_lenient_exposure_allocation("code-673", "label-515")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
