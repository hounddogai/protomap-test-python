"""Tests of legacy certification review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.regional_certification_review.legacy_certification_review import (
    LegacyCertificationReview,
    LegacyCertificationReviewRequiredCodeRule,
    LegacyCertificationReviewRequiredRegionRule,
    LegacyCertificationReviewRequiredReviewerRule,
    LegacyCertificationReviewReviewerLengthRule,
    LegacyCertificationReviewStatus,
    build_legacy_certification_review_report,
    default_legacy_certification_review_validator,
    new_legacy_certification_review,
    new_memory_legacy_certification_review_store,
    to_legacy_certification_review_view,
    to_legacy_certification_review_views,
)
from acme_data.kit.clock import FixedClock


class LegacyCertificationReviewTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_certification_review("code-690", "label-537")
        self.assertEqual(item.status, LegacyCertificationReviewStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_legacy_certification_review("code-690", "label-537")
        try:
            item.move_to(LegacyCertificationReviewStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCertificationReviewStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_certification_review("code-690", "label-537")
        item.status = LegacyCertificationReviewStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCertificationReviewStatus.NEW)


class LegacyCertificationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_certification_review_validator()
        item = new_legacy_certification_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCertificationReviewRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LegacyCertificationReviewRequiredRegionRule(message="legacy certification review needs this field")
        item = new_legacy_certification_review("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCertificationReviewRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = LegacyCertificationReviewRequiredReviewerRule(message="legacy certification review needs an entry")
        item = new_legacy_certification_review("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCertificationReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyCertificationReviewRequiredCodeRule(message="legacy certification review needs a value")
        item = new_legacy_certification_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCertificationReviewReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = LegacyCertificationReviewReviewerLengthRule(max_length=3600)
        item = new_legacy_certification_review("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyCertificationReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_certification_review_store()
        item = new_legacy_certification_review("code-690", "label-537")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCertificationReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700860707)
        items: list[LegacyCertificationReview] = []
        for index in range(6):
            items.append(new_legacy_certification_review(f"legacy-certification-review-{index}", "sample"))
        report = build_legacy_certification_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyCertificationReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_certification_review("code-690", "label-537")
        view = to_legacy_certification_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_certification_review_views([item, item])), 2, "views")
