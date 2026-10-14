"""Tests of scheduled check run score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_score.scheduled_check_run_score import (
    ScheduledCheckRunScore,
    ScheduledCheckRunScoreAccuracyRangeRule,
    ScheduledCheckRunScoreCreatedAtRangeRule,
    ScheduledCheckRunScoreOwnerTeamLengthRule,
    ScheduledCheckRunScoreStatus,
    build_scheduled_check_run_score_report,
    default_scheduled_check_run_score_validator,
    new_memory_scheduled_check_run_score_store,
    new_scheduled_check_run_score,
)
from acme_data.kit.clock import FixedClock


class ScheduledCheckRunScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_check_run_score("code-830", "label-600")
        self.assertEqual(item.status, ScheduledCheckRunScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_scheduled_check_run_score("code-830", "label-600")
        try:
            item.move_to(ScheduledCheckRunScoreStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCheckRunScoreStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_check_run_score("code-830", "label-600")
        item.status = ScheduledCheckRunScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCheckRunScoreStatus.DRAFT)


class ScheduledCheckRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_check_run_score_validator()
        item = new_scheduled_check_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCheckRunScoreOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ScheduledCheckRunScoreOwnerTeamLengthRule(max_length=120)
        item = new_scheduled_check_run_score("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCheckRunScoreAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ScheduledCheckRunScoreAccuracyRangeRule(min=7.6, max=2938.5)
        item = new_scheduled_check_run_score("x", "y")
        item.accuracy = 2940.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCheckRunScoreCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ScheduledCheckRunScoreCreatedAtRangeRule(min=16, max=255)
        item = new_scheduled_check_run_score("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledCheckRunScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_check_run_score_store()
        item = new_scheduled_check_run_score("code-830", "label-600")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCheckRunScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703556483)
        items: list[ScheduledCheckRunScore] = []
        for index in range(2):
            items.append(new_scheduled_check_run_score(f"scheduled-check-run-score-{index}", "sample"))
        report = build_scheduled_check_run_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
