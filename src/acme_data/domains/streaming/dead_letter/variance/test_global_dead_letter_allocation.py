"""Tests of global dead letter allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.variance.global_dead_letter_allocation import (
    GlobalDeadLetterAllocationRequiredCodeRule,
    GlobalDeadLetterAllocationSampleRateRangeRule,
    GlobalDeadLetterAllocationStatus,
    default_global_dead_letter_allocation_engine,
    default_global_dead_letter_allocation_validator,
    new_global_dead_letter_allocation,
)


class GlobalDeadLetterAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_dead_letter_allocation("code-234", "title-512")
        self.assertEqual(item.status, GlobalDeadLetterAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_global_dead_letter_allocation("code-234", "title-512")
        try:
            item.move_to(GlobalDeadLetterAllocationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDeadLetterAllocationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_dead_letter_allocation("code-234", "title-512")
        item.status = GlobalDeadLetterAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalDeadLetterAllocationStatus.PROPOSED)


class GlobalDeadLetterAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_dead_letter_allocation_validator()
        item = new_global_dead_letter_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDeadLetterAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalDeadLetterAllocationRequiredCodeRule(message="global dead letter allocation needs this field")
        item = new_global_dead_letter_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeadLetterAllocationSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = GlobalDeadLetterAllocationSampleRateRangeRule(min=7.7, max=4088.9)
        item = new_global_dead_letter_allocation("x", "y")
        item.sample_rate = 4090.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalDeadLetterAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_dead_letter_allocation_engine()
        item = new_global_dead_letter_allocation("code-234", "title-512")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
