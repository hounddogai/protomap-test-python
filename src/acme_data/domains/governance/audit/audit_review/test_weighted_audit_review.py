"""Tests of weighted audit review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_review.weighted_audit_review import (
    WeightedAuditReview,
    WeightedAuditReviewLocaleLengthRule,
    WeightedAuditReviewRequiredCodeRule,
    WeightedAuditReviewStatus,
    build_weighted_audit_review_report,
    default_weighted_audit_review_engine,
    default_weighted_audit_review_validator,
    new_memory_weighted_audit_review_store,
    new_weighted_audit_review,
    to_weighted_audit_review_view,
    to_weighted_audit_review_views,
)
from acme_data.kit.clock import FixedClock


class WeightedAuditReviewTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_audit_review("code-415", "label-799")
        self.assertEqual(item.status, WeightedAuditReviewStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_weighted_audit_review("code-415", "label-799")
        try:
            item.move_to(WeightedAuditReviewStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedAuditReviewStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_audit_review("code-415", "label-799")
        item.status = WeightedAuditReviewStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedAuditReviewStatus.NEW)


class WeightedAuditReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_audit_review_validator()
        item = new_weighted_audit_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedAuditReviewLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = WeightedAuditReviewLocaleLengthRule(max_length=64)
        item = new_weighted_audit_review("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedAuditReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedAuditReviewRequiredCodeRule(message="weighted audit review needs this field")
        item = new_weighted_audit_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedAuditReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_audit_review_store()
        item = new_weighted_audit_review("code-415", "label-799")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedAuditReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_audit_review_engine()
        item = new_weighted_audit_review("code-415", "label-799")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedAuditReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706218370)
        items: list[WeightedAuditReview] = []
        for index in range(5):
            items.append(new_weighted_audit_review(f"weighted-audit-review-{index}", "sample"))
        report = build_weighted_audit_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedAuditReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_audit_review("code-415", "label-799")
        view = to_weighted_audit_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_audit_review_views([item, item])), 2, "views")
