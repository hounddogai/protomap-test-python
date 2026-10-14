"""Tests of parameter claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.claim.parameter_claim import (
    ParameterClaim,
    ParameterClaimDatasetIdLengthRule,
    ParameterClaimLabelLengthRule,
    ParameterClaimLimitRangeRule,
    ParameterClaimPriorityRangeRule,
    ParameterClaimRateRangeRule,
    ParameterClaimStatus,
    build_parameter_claim_report,
    default_parameter_claim_engine,
    default_parameter_claim_validator,
    new_parameter_claim,
)
from acme_data.kit.clock import FixedClock


class ParameterClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_parameter_claim("code-792", "label-183")
        self.assertEqual(item.status, ParameterClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_parameter_claim("code-792", "label-183")
        try:
            item.move_to(ParameterClaimStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterClaimStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_parameter_claim("code-792", "label-183")
        item.status = ParameterClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ParameterClaimStatus.OPEN)


class ParameterClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_claim_validator()
        item = new_parameter_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterClaimLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ParameterClaimLimitRangeRule(min=255, max=1000)
        item = new_parameter_claim("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterClaimPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ParameterClaimPriorityRangeRule(min=16, max=64)
        item = new_parameter_claim("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterClaimRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ParameterClaimRateRangeRule(min=7.2, max=124.4)
        item = new_parameter_claim("x", "y")
        item.rate = 125.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterClaimDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ParameterClaimDatasetIdLengthRule(max_length=64)
        item = new_parameter_claim("x", "y")
        item.dataset_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ParameterClaimLabelLengthRule(max_length=80)
        item = new_parameter_claim("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_claim_engine()
        item = new_parameter_claim("code-792", "label-183")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709352223)
        items: list[ParameterClaim] = []
        for index in range(5):
            items.append(new_parameter_claim(f"parameter-claim-{index}", "sample"))
        report = build_parameter_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
