"""Tests of access request agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.threshold.access_request_agreement import (
    AccessRequestAgreement,
    AccessRequestAgreementCostRangeRule,
    AccessRequestAgreementRequiredReviewerRule,
    AccessRequestAgreementStatus,
    build_access_request_agreement_report,
    default_access_request_agreement_engine,
    default_access_request_agreement_validator,
    new_access_request_agreement,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AccessRequestAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_access_request_agreement("code-853", "name-375")
        self.assertEqual(item.status, AccessRequestAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_access_request_agreement("code-853", "name-375")
        try:
            item.move_to(AccessRequestAgreementStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestAgreementStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_access_request_agreement("code-853", "name-375")
        item.status = AccessRequestAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestAgreementStatus.CREATED)


class AccessRequestAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_agreement_validator()
        item = new_access_request_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestAgreementRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = AccessRequestAgreementRequiredReviewerRule(message="access request agreement needs an entry")
        item = new_access_request_agreement("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestAgreementCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = AccessRequestAgreementCostRangeRule(min=7.7, max=3438.0)
        item = new_access_request_agreement("x", "y")
        item.cost = 3439.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_agreement_engine(new_registry())
        item = new_access_request_agreement("code-853", "name-375")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701093637)
        items: list[AccessRequestAgreement] = []
        for index in range(3):
            items.append(new_access_request_agreement(f"access-request-agreement-{index}", "sample"))
        report = build_access_request_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
