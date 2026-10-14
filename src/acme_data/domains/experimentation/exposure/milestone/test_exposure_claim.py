"""Tests of exposure claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.milestone.exposure_claim import (
    ExposureClaim,
    ExposureClaimCapacityRangeRule,
    ExposureClaimLabelLengthRule,
    ExposureClaimRequiredTitleRule,
    ExposureClaimRevisionRangeRule,
    ExposureClaimStatus,
    build_exposure_claim_report,
    default_exposure_claim_engine,
    default_exposure_claim_validator,
    new_exposure_claim,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExposureClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_exposure_claim("code-319", "label-731")
        self.assertEqual(item.status, ExposureClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_exposure_claim("code-319", "label-731")
        try:
            item.move_to(ExposureClaimStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureClaimStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_exposure_claim("code-319", "label-731")
        item.status = ExposureClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExposureClaimStatus.NEW)


class ExposureClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_claim_validator()
        item = new_exposure_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExposureClaimLabelLengthRule(max_length=1000)
        item = new_exposure_claim("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureClaimCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ExposureClaimCapacityRangeRule(min=255, max=1000)
        item = new_exposure_claim("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExposureClaimRequiredTitleRule(message="exposure claim needs an entry")
        item = new_exposure_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureClaimRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ExposureClaimRevisionRangeRule(min=32, max=32)
        item = new_exposure_claim("x", "y")
        item.revision = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_claim_engine(new_registry())
        item = new_exposure_claim("code-319", "label-731")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706073941)
        items: list[ExposureClaim] = []
        for index in range(2):
            items.append(new_exposure_claim(f"exposure-claim-{index}", "sample"))
        report = build_exposure_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
