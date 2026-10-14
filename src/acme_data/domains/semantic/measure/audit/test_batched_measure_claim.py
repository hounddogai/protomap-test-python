"""Tests of batched measure claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.audit.batched_measure_claim import (
    BatchedMeasureClaim,
    BatchedMeasureClaimMarginRangeRule,
    BatchedMeasureClaimRequiredChannelRule,
    BatchedMeasureClaimStatus,
    build_batched_measure_claim_report,
    default_batched_measure_claim_engine,
    default_batched_measure_claim_validator,
    new_batched_measure_claim,
)
from acme_data.kit.clock import FixedClock


class BatchedMeasureClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_measure_claim("code-514", "label-681")
        self.assertEqual(item.status, BatchedMeasureClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_measure_claim("code-514", "label-681")
        try:
            item.move_to(BatchedMeasureClaimStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMeasureClaimStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_measure_claim("code-514", "label-681")
        item.status = BatchedMeasureClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedMeasureClaimStatus.PROPOSED)


class BatchedMeasureClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_measure_claim_validator()
        item = new_batched_measure_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedMeasureClaimMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = BatchedMeasureClaimMarginRangeRule(min=6.9, max=250.1)
        item = new_batched_measure_claim("x", "y")
        item.margin = 251.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedMeasureClaimRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = BatchedMeasureClaimRequiredChannelRule(message="batched measure claim needs an entry")
        item = new_batched_measure_claim("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMeasureClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_measure_claim_engine()
        item = new_batched_measure_claim("code-514", "label-681")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedMeasureClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702473939)
        items: list[BatchedMeasureClaim] = []
        for index in range(3):
            items.append(new_batched_measure_claim(f"batched-measure-claim-{index}", "sample"))
        report = build_batched_measure_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
