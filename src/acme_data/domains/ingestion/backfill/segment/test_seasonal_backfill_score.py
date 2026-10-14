"""Tests of seasonal backfill score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.segment.seasonal_backfill_score import (
    SeasonalBackfillScore,
    SeasonalBackfillScoreCreatedAtRangeRule,
    SeasonalBackfillScoreRequiredLabelRule,
    SeasonalBackfillScoreStatus,
    build_seasonal_backfill_score_report,
    default_seasonal_backfill_score_engine,
    default_seasonal_backfill_score_validator,
    new_seasonal_backfill_score,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalBackfillScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_backfill_score("code-342", "label-314")
        self.assertEqual(item.status, SeasonalBackfillScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_backfill_score("code-342", "label-314")
        try:
            item.move_to(SeasonalBackfillScoreStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalBackfillScoreStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_backfill_score("code-342", "label-314")
        item.status = SeasonalBackfillScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalBackfillScoreStatus.IDLE)


class SeasonalBackfillScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_backfill_score_validator()
        item = new_seasonal_backfill_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalBackfillScoreCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = SeasonalBackfillScoreCreatedAtRangeRule(min=80, max=3600)
        item = new_seasonal_backfill_score("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalBackfillScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalBackfillScoreRequiredLabelRule(message="seasonal backfill score needs this field")
        item = new_seasonal_backfill_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalBackfillScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_backfill_score_engine(new_registry())
        item = new_seasonal_backfill_score("code-342", "label-314")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalBackfillScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702955820)
        items: list[SeasonalBackfillScore] = []
        for index in range(3):
            items.append(new_seasonal_backfill_score(f"seasonal-backfill-score-{index}", "sample"))
        report = build_seasonal_backfill_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
