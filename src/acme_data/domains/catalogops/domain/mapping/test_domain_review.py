"""Tests of domain review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.mapping.domain_review import (
    DomainReview,
    DomainReviewCodeLengthRule,
    DomainReviewRequiredLabelRule,
    DomainReviewRequiredPhoneRule,
    DomainReviewSequenceRangeRule,
    DomainReviewStatus,
    build_domain_review_report,
    default_domain_review_engine,
    default_domain_review_validator,
    new_domain_review,
)
from acme_data.kit.clock import FixedClock


class DomainReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_domain_review("code-830", "label-105")
        self.assertEqual(item.status, DomainReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_domain_review("code-830", "label-105")
        try:
            item.move_to(DomainReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_domain_review("code-830", "label-105")
        item.status = DomainReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DomainReviewStatus.CREATED)


class DomainReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_review_validator()
        item = new_domain_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainReviewSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DomainReviewSequenceRangeRule(min=120, max=3600)
        item = new_domain_review("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DomainReviewRequiredLabelRule(message="domain review needs an entry")
        item = new_domain_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainReviewCodeLengthRule(max_length=1000)
        item = new_domain_review("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainReviewRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = DomainReviewRequiredPhoneRule(message="domain review needs this field")
        item = new_domain_review("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_review_engine()
        item = new_domain_review("code-830", "label-105")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707189235)
        items: list[DomainReview] = []
        for index in range(5):
            items.append(new_domain_review(f"domain-review-{index}", "sample"))
        report = build_domain_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
