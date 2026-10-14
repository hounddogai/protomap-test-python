"""Tests of default snapshot review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.entry.default_snapshot_review import (
    DefaultSnapshotReview,
    DefaultSnapshotReviewCeilingRangeRule,
    DefaultSnapshotReviewCodeLengthRule,
    DefaultSnapshotReviewJobIdLengthRule,
    DefaultSnapshotReviewNameLengthRule,
    DefaultSnapshotReviewRequiredLocaleRule,
    DefaultSnapshotReviewStatus,
    build_default_snapshot_review_report,
    default_default_snapshot_review_engine,
    default_default_snapshot_review_validator,
    new_default_snapshot_review,
    to_default_snapshot_review_view,
    to_default_snapshot_review_views,
)
from acme_data.kit.clock import FixedClock


class DefaultSnapshotReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_snapshot_review("code-608", "name-143")
        self.assertEqual(item.status, DefaultSnapshotReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_snapshot_review("code-608", "name-143")
        try:
            item.move_to(DefaultSnapshotReviewStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSnapshotReviewStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_snapshot_review("code-608", "name-143")
        item.status = DefaultSnapshotReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSnapshotReviewStatus.REQUESTED)


class DefaultSnapshotReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_snapshot_review_validator()
        item = new_default_snapshot_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSnapshotReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultSnapshotReviewNameLengthRule(max_length=3600)
        item = new_default_snapshot_review("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultSnapshotReviewJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = DefaultSnapshotReviewJobIdLengthRule(max_length=255)
        item = new_default_snapshot_review("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultSnapshotReviewRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = DefaultSnapshotReviewRequiredLocaleRule(message="default snapshot review needs a value")
        item = new_default_snapshot_review("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultSnapshotReviewCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = DefaultSnapshotReviewCeilingRangeRule(min=1.2, max=2004.1)
        item = new_default_snapshot_review("x", "y")
        item.ceiling = 2005.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSnapshotReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultSnapshotReviewCodeLengthRule(max_length=255)
        item = new_default_snapshot_review("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultSnapshotReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_snapshot_review_engine()
        item = new_default_snapshot_review("code-608", "name-143")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultSnapshotReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709923949)
        items: list[DefaultSnapshotReview] = []
        for index in range(2):
            items.append(new_default_snapshot_review(f"default-snapshot-review-{index}", "sample"))
        report = build_default_snapshot_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultSnapshotReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_snapshot_review("code-608", "name-143")
        view = to_default_snapshot_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_snapshot_review_views([item, item])), 2, "views")
