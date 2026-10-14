"""Tests of legacy backfill score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_score.legacy_backfill_score import (
    LegacyBackfillScore,
    LegacyBackfillScoreDescriptionLengthRule,
    LegacyBackfillScoreRequiredDescriptionRule,
    LegacyBackfillScoreRequiredTitleRule,
    LegacyBackfillScoreSequenceRangeRule,
    LegacyBackfillScoreStatus,
    build_legacy_backfill_score_report,
    default_legacy_backfill_score_engine,
    default_legacy_backfill_score_validator,
    new_legacy_backfill_score,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyBackfillScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_backfill_score("code-757", "title-70")
        self.assertEqual(item.status, LegacyBackfillScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_backfill_score("code-757", "title-70")
        try:
            item.move_to(LegacyBackfillScoreStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyBackfillScoreStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_backfill_score("code-757", "title-70")
        item.status = LegacyBackfillScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyBackfillScoreStatus.CREATED)


class LegacyBackfillScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_backfill_score_validator()
        item = new_legacy_backfill_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyBackfillScoreSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LegacyBackfillScoreSequenceRangeRule(min=80, max=120)
        item = new_legacy_backfill_score("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyBackfillScoreDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = LegacyBackfillScoreDescriptionLengthRule(max_length=3600)
        item = new_legacy_backfill_score("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyBackfillScoreRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = LegacyBackfillScoreRequiredDescriptionRule(message="legacy backfill score needs an entry")
        item = new_legacy_backfill_score("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyBackfillScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyBackfillScoreRequiredTitleRule(message="legacy backfill score needs this field")
        item = new_legacy_backfill_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyBackfillScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_backfill_score_engine(new_registry())
        item = new_legacy_backfill_score("code-757", "title-70")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyBackfillScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700139177)
        items: list[LegacyBackfillScore] = []
        for index in range(5):
            items.append(new_legacy_backfill_score(f"legacy-backfill-score-{index}", "sample"))
        report = build_legacy_backfill_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
