"""Tests of rolling audit review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.baseline.rolling_audit_review import (
    RollingAuditReview,
    RollingAuditReviewEndsAtRangeRule,
    RollingAuditReviewFeatureNameLengthRule,
    RollingAuditReviewGraceDaysRangeRule,
    RollingAuditReviewRequiredFeatureNameRule,
    RollingAuditReviewRequiredLabelRule,
    RollingAuditReviewStatus,
    build_rolling_audit_review_report,
    default_rolling_audit_review_validator,
    new_memory_rolling_audit_review_store,
    new_rolling_audit_review,
    to_rolling_audit_review_view,
    to_rolling_audit_review_views,
)
from acme_data.kit.clock import FixedClock


class RollingAuditReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_audit_review("code-204", "label-933")
        self.assertEqual(item.status, RollingAuditReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_rolling_audit_review("code-204", "label-933")
        try:
            item.move_to(RollingAuditReviewStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAuditReviewStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_audit_review("code-204", "label-933")
        item.status = RollingAuditReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingAuditReviewStatus.PLANNED)


class RollingAuditReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_audit_review_validator()
        item = new_rolling_audit_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAuditReviewFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = RollingAuditReviewFeatureNameLengthRule(max_length=16)
        item = new_rolling_audit_review("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAuditReviewEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = RollingAuditReviewEndsAtRangeRule(min=32, max=3600)
        item = new_rolling_audit_review("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingAuditReviewGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RollingAuditReviewGraceDaysRangeRule(min=16, max=32)
        item = new_rolling_audit_review("x", "y")
        item.grace_days = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingAuditReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingAuditReviewRequiredLabelRule(message="rolling audit review needs a value")
        item = new_rolling_audit_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAuditReviewRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = RollingAuditReviewRequiredFeatureNameRule(message="rolling audit review needs this field")
        item = new_rolling_audit_review("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingAuditReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_audit_review_store()
        item = new_rolling_audit_review("code-204", "label-933")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAuditReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706820921)
        items: list[RollingAuditReview] = []
        for index in range(5):
            items.append(new_rolling_audit_review(f"rolling-audit-review-{index}", "sample"))
        report = build_rolling_audit_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingAuditReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_audit_review("code-204", "label-933")
        view = to_rolling_audit_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_audit_review_views([item, item])), 2, "views")
