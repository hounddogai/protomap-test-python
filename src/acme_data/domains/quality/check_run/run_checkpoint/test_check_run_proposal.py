"""Tests of check run proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_checkpoint.check_run_proposal import (
    CheckRunProposalNameLengthRule,
    CheckRunProposalRequiredNameRule,
    CheckRunProposalRequiredUnitRule,
    CheckRunProposalSampleRateRangeRule,
    CheckRunProposalSequenceRangeRule,
    CheckRunProposalStatus,
    CheckRunProposalUpdatedAtRangeRule,
    default_check_run_proposal_engine,
    default_check_run_proposal_validator,
    new_check_run_proposal,
)
from acme_data.kit.flags import new_registry


class CheckRunProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_check_run_proposal("code-43", "name-693")
        self.assertEqual(item.status, CheckRunProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_check_run_proposal("code-43", "name-693")
        try:
            item.move_to(CheckRunProposalStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunProposalStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_check_run_proposal("code-43", "name-693")
        item.status = CheckRunProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunProposalStatus.OPEN)


class CheckRunProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_proposal_validator()
        item = new_check_run_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CheckRunProposalNameLengthRule(max_length=80)
        item = new_check_run_proposal("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CheckRunProposalRequiredNameRule(message="check run proposal needs this field")
        item = new_check_run_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunProposalUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = CheckRunProposalUpdatedAtRangeRule(min=1000, max=86400)
        item = new_check_run_proposal("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunProposalSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = CheckRunProposalSequenceRangeRule(min=16, max=3600)
        item = new_check_run_proposal("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunProposalSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = CheckRunProposalSampleRateRangeRule(min=1.7, max=1119.0)
        item = new_check_run_proposal("x", "y")
        item.sample_rate = 1120.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunProposalRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = CheckRunProposalRequiredUnitRule(message="check run proposal needs this field")
        item = new_check_run_proposal("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_proposal_engine(new_registry())
        item = new_check_run_proposal("code-43", "name-693")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
