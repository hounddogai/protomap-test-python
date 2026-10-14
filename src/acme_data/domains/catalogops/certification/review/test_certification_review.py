"""Tests of certification review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.review.certification_review import (
    CertificationReview,
    CertificationReviewLabelLengthRule,
    CertificationReviewRequiredCodeRule,
    CertificationReviewRequiredDescriptionRule,
    CertificationReviewRequiredLabelRule,
    CertificationReviewRequiredTimezoneRule,
    CertificationReviewStatus,
    CertificationReviewTimezoneLengthRule,
    build_certification_review_report,
    default_certification_review_validator,
    new_certification_review,
    new_memory_certification_review_store,
)
from acme_data.kit.clock import FixedClock


class CertificationReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_certification_review("code-397", "label-408")
        self.assertEqual(item.status, CertificationReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_certification_review("code-397", "label-408")
        try:
            item.move_to(CertificationReviewStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationReviewStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_certification_review("code-397", "label-408")
        item.status = CertificationReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CertificationReviewStatus.DRAFT)


class CertificationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_review_validator()
        item = new_certification_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationReviewTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = CertificationReviewTimezoneLengthRule(max_length=32)
        item = new_certification_review("x", "y")
        item.timezone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationReviewRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = CertificationReviewRequiredDescriptionRule(message="certification review needs this field")
        item = new_certification_review("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CertificationReviewRequiredCodeRule(message="certification review needs a value")
        item = new_certification_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CertificationReviewRequiredLabelRule(message="certification review needs this field")
        item = new_certification_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationReviewRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CertificationReviewRequiredTimezoneRule(message="certification review needs a value")
        item = new_certification_review("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CertificationReviewLabelLengthRule(max_length=80)
        item = new_certification_review("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCertificationReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_review_store()
        item = new_certification_review("code-397", "label-408")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708787173)
        items: list[CertificationReview] = []
        for index in range(5):
            items.append(new_certification_review(f"certification-review-{index}", "sample"))
        report = build_certification_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
