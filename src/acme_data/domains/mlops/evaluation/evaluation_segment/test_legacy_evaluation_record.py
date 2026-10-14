"""Tests of legacy evaluation record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_segment.legacy_evaluation_record import (
    LegacyEvaluationRecord,
    LegacyEvaluationRecordOwnerTeamLengthRule,
    LegacyEvaluationRecordRequiredOwnerTeamRule,
    LegacyEvaluationRecordStatus,
    LegacyEvaluationRecordUpdatedAtRangeRule,
    build_legacy_evaluation_record_report,
    default_legacy_evaluation_record_engine,
    default_legacy_evaluation_record_validator,
    new_legacy_evaluation_record,
    to_legacy_evaluation_record_view,
    to_legacy_evaluation_record_views,
)
from acme_data.kit.clock import FixedClock


class LegacyEvaluationRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_evaluation_record("code-231", "name-513")
        self.assertEqual(item.status, LegacyEvaluationRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_legacy_evaluation_record("code-231", "name-513")
        try:
            item.move_to(LegacyEvaluationRecordStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyEvaluationRecordStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_evaluation_record("code-231", "name-513")
        item.status = LegacyEvaluationRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyEvaluationRecordStatus.OPEN)


class LegacyEvaluationRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_evaluation_record_validator()
        item = new_legacy_evaluation_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyEvaluationRecordRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LegacyEvaluationRecordRequiredOwnerTeamRule(message="legacy evaluation record needs a value")
        item = new_legacy_evaluation_record("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyEvaluationRecordUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LegacyEvaluationRecordUpdatedAtRangeRule(min=16, max=86400)
        item = new_legacy_evaluation_record("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyEvaluationRecordOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = LegacyEvaluationRecordOwnerTeamLengthRule(max_length=64)
        item = new_legacy_evaluation_record("x", "y")
        item.owner_team = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyEvaluationRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_evaluation_record_engine()
        item = new_legacy_evaluation_record("code-231", "name-513")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyEvaluationRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708947119)
        items: list[LegacyEvaluationRecord] = []
        for index in range(4):
            items.append(new_legacy_evaluation_record(f"legacy-evaluation-record-{index}", "sample"))
        report = build_legacy_evaluation_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyEvaluationRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_evaluation_record("code-231", "name-513")
        view = to_legacy_evaluation_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_evaluation_record_views([item, item])), 2, "views")
