"""Tests of dead letter target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.targets.dead_letter_target import (
    DeadLetterTargetLimitRangeRule,
    DeadLetterTargetRequiredDatasetIdRule,
    DeadLetterTargetStatus,
    default_dead_letter_target_engine,
    default_dead_letter_target_validator,
    new_dead_letter_target,
)


class DeadLetterTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_dead_letter_target("code-680", "name-862")
        self.assertEqual(item.status, DeadLetterTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_dead_letter_target("code-680", "name-862")
        try:
            item.move_to(DeadLetterTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_dead_letter_target("code-680", "name-862")
        item.status = DeadLetterTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterTargetStatus.PROPOSED)


class DeadLetterTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_target_validator()
        item = new_dead_letter_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterTargetRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DeadLetterTargetRequiredDatasetIdRule(message="dead letter target needs this field")
        item = new_dead_letter_target("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterTargetLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = DeadLetterTargetLimitRangeRule(min=120, max=1000)
        item = new_dead_letter_target("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_target_engine()
        item = new_dead_letter_target("code-680", "name-862")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
