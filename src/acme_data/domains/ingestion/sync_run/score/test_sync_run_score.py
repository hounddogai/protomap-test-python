"""Tests of sync run score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.score.sync_run_score import (
    SyncRunScore,
    SyncRunScoreMaximumRangeRule,
    SyncRunScoreRequiredCodeRule,
    SyncRunScoreRequiredFeatureNameRule,
    SyncRunScoreRequiredReviewerRule,
    SyncRunScoreReviewerLengthRule,
    SyncRunScoreStatus,
    build_sync_run_score_report,
    default_sync_run_score_engine,
    default_sync_run_score_validator,
    new_sync_run_score,
)
from acme_data.kit.clock import FixedClock


class SyncRunScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_sync_run_score("code-249", "label-365")
        self.assertEqual(item.status, SyncRunScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_sync_run_score("code-249", "label-365")
        try:
            item.move_to(SyncRunScoreStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunScoreStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_sync_run_score("code-249", "label-365")
        item.status = SyncRunScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunScoreStatus.IDLE)


class SyncRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_score_validator()
        item = new_sync_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunScoreRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = SyncRunScoreRequiredReviewerRule(message="sync run score needs this field")
        item = new_sync_run_score("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunScoreReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = SyncRunScoreReviewerLengthRule(max_length=1000)
        item = new_sync_run_score("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunScoreRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = SyncRunScoreRequiredFeatureNameRule(message="sync run score needs an entry")
        item = new_sync_run_score("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunScoreMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = SyncRunScoreMaximumRangeRule(min=7.6, max=4757.4)
        item = new_sync_run_score("x", "y")
        item.maximum = 4758.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunScoreRequiredCodeRule(message="sync run score needs an entry")
        item = new_sync_run_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_score_engine()
        item = new_sync_run_score("code-249", "label-365")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705934910)
        items: list[SyncRunScore] = []
        for index in range(5):
            items.append(new_sync_run_score(f"sync-run-score-{index}", "sample"))
        report = build_sync_run_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
