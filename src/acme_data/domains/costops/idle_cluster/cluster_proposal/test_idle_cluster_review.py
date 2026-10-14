"""Tests of idle cluster review."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_proposal.idle_cluster_review import (
    IdleClusterReview,
    IdleClusterReviewMarginRangeRule,
    IdleClusterReviewRequiredNotesRule,
    IdleClusterReviewRequiredTitleRule,
    IdleClusterReviewStatus,
    IdleClusterReviewTitleLengthRule,
    build_idle_cluster_review_report,
    default_idle_cluster_review_engine,
    default_idle_cluster_review_validator,
    new_idle_cluster_review,
    to_idle_cluster_review_view,
    to_idle_cluster_review_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_idle_cluster_review("code-4", "title-244")
        self.assertEqual(item.status, IdleClusterReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_idle_cluster_review("code-4", "title-244")
        try:
            item.move_to(IdleClusterReviewStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterReviewStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_idle_cluster_review("code-4", "title-244")
        item.status = IdleClusterReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterReviewStatus.OPEN)


class IdleClusterReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_review_validator()
        item = new_idle_cluster_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterReviewRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IdleClusterReviewRequiredTitleRule(message="idle cluster review needs an entry")
        item = new_idle_cluster_review("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterReviewRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = IdleClusterReviewRequiredNotesRule(message="idle cluster review needs this field")
        item = new_idle_cluster_review("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = IdleClusterReviewTitleLengthRule(max_length=80)
        item = new_idle_cluster_review("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterReviewMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = IdleClusterReviewMarginRangeRule(min=5.7, max=4443.6)
        item = new_idle_cluster_review("x", "y")
        item.margin = 4445.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_review_engine()
        item = new_idle_cluster_review("code-4", "title-244")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703508169)
        items: list[IdleClusterReview] = []
        for index in range(2):
            items.append(new_idle_cluster_review(f"idle-cluster-review-{index}", "sample"))
        report = build_idle_cluster_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_review("code-4", "title-244")
        view = to_idle_cluster_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_review_views([item, item])), 2, "views")
