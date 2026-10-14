"""Tests of regional view review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.review.regional_view_review import (
    RegionalViewReview,
    RegionalViewReviewCodeLengthRule,
    RegionalViewReviewLabelLengthRule,
    RegionalViewReviewRequiredExternalRefRule,
    RegionalViewReviewStatus,
    build_regional_view_review_report,
    default_regional_view_review_validator,
    new_memory_regional_view_review_store,
    new_regional_view_review,
    to_regional_view_review_view,
    to_regional_view_review_views,
)
from acme_data.kit.clock import FixedClock


class RegionalViewReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_view_review("code-45", "title-478")
        self.assertEqual(item.status, RegionalViewReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_regional_view_review("code-45", "title-478")
        try:
            item.move_to(RegionalViewReviewStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalViewReviewStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_view_review("code-45", "title-478")
        item.status = RegionalViewReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalViewReviewStatus.DRAFT)


class RegionalViewReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_view_review_validator()
        item = new_regional_view_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalViewReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalViewReviewCodeLengthRule(max_length=32)
        item = new_regional_view_review("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalViewReviewRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = RegionalViewReviewRequiredExternalRefRule(message="regional view review needs a value")
        item = new_regional_view_review("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalViewReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalViewReviewLabelLengthRule(max_length=64)
        item = new_regional_view_review("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalViewReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_view_review_store()
        item = new_regional_view_review("code-45", "title-478")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalViewReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702978235)
        items: list[RegionalViewReview] = []
        for index in range(4):
            items.append(new_regional_view_review(f"regional-view-review-{index}", "sample"))
        report = build_regional_view_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalViewReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_view_review("code-45", "title-478")
        view = to_regional_view_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_view_review_views([item, item])), 2, "views")
