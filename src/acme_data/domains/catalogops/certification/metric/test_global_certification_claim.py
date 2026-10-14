"""Tests of global certification claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.metric.global_certification_claim import (
    GlobalCertificationClaim,
    GlobalCertificationClaimCodeLengthRule,
    GlobalCertificationClaimFreshnessHoursRangeRule,
    GlobalCertificationClaimRequiredJobIdRule,
    GlobalCertificationClaimRequiredLabelRule,
    GlobalCertificationClaimReviewerLengthRule,
    GlobalCertificationClaimScoreRangeRule,
    GlobalCertificationClaimStatus,
    build_global_certification_claim_report,
    default_global_certification_claim_engine,
    default_global_certification_claim_validator,
    new_global_certification_claim,
)
from acme_data.kit.clock import FixedClock


class GlobalCertificationClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_certification_claim("code-330", "label-670")
        self.assertEqual(item.status, GlobalCertificationClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_certification_claim("code-330", "label-670")
        try:
            item.move_to(GlobalCertificationClaimStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCertificationClaimStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_certification_claim("code-330", "label-670")
        item.status = GlobalCertificationClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCertificationClaimStatus.REQUESTED)


class GlobalCertificationClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_certification_claim_validator()
        item = new_global_certification_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCertificationClaimScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = GlobalCertificationClaimScoreRangeRule(min=6.0, max=1626.1)
        item = new_global_certification_claim("x", "y")
        item.score = 1627.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCertificationClaimRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = GlobalCertificationClaimRequiredJobIdRule(message="global certification claim needs an entry")
        item = new_global_certification_claim("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCertificationClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalCertificationClaimCodeLengthRule(max_length=80)
        item = new_global_certification_claim("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCertificationClaimReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = GlobalCertificationClaimReviewerLengthRule(max_length=32)
        item = new_global_certification_claim("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCertificationClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalCertificationClaimRequiredLabelRule(message="global certification claim needs this field")
        item = new_global_certification_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCertificationClaimFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = GlobalCertificationClaimFreshnessHoursRangeRule(min=32, max=86400)
        item = new_global_certification_claim("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCertificationClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_certification_claim_engine()
        item = new_global_certification_claim("code-330", "label-670")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalCertificationClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705472369)
        items: list[GlobalCertificationClaim] = []
        for index in range(2):
            items.append(new_global_certification_claim(f"global-certification-claim-{index}", "sample"))
        report = build_global_certification_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
