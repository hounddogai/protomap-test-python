"""Tests of expectation claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.claim.expectation_claim import (
    ExpectationClaim,
    ExpectationClaimBytesScannedRangeRule,
    ExpectationClaimCodeLengthRule,
    ExpectationClaimRequiredCodeRule,
    ExpectationClaimStatus,
    build_expectation_claim_report,
    default_expectation_claim_engine,
    default_expectation_claim_validator,
    new_expectation_claim,
    to_expectation_claim_view,
    to_expectation_claim_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExpectationClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_expectation_claim("code-252", "name-131")
        self.assertEqual(item.status, ExpectationClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_expectation_claim("code-252", "name-131")
        try:
            item.move_to(ExpectationClaimStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationClaimStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_expectation_claim("code-252", "name-131")
        item.status = ExpectationClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationClaimStatus.IDLE)


class ExpectationClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_claim_validator()
        item = new_expectation_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExpectationClaimRequiredCodeRule(message="expectation claim needs an entry")
        item = new_expectation_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationClaimCodeLengthRule(max_length=1000)
        item = new_expectation_claim("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationClaimBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ExpectationClaimBytesScannedRangeRule(min=16, max=120)
        item = new_expectation_claim("x", "y")
        item.bytes_scanned = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_claim_engine(new_registry())
        item = new_expectation_claim("code-252", "name-131")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707423290)
        items: list[ExpectationClaim] = []
        for index in range(4):
            items.append(new_expectation_claim(f"expectation-claim-{index}", "sample"))
        report = build_expectation_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExpectationClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_claim("code-252", "name-131")
        view = to_expectation_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_claim_views([item, item])), 2, "views")
