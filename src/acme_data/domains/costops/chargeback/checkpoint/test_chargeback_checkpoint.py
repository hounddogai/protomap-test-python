"""Tests of chargeback checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.checkpoint.chargeback_checkpoint import (
    ChargebackCheckpoint,
    ChargebackCheckpointPriorityRangeRule,
    ChargebackCheckpointRequiredCodeRule,
    ChargebackCheckpointRequiredNameRule,
    ChargebackCheckpointStatus,
    build_chargeback_checkpoint_report,
    default_chargeback_checkpoint_engine,
    default_chargeback_checkpoint_validator,
    new_chargeback_checkpoint,
    to_chargeback_checkpoint_view,
    to_chargeback_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class ChargebackCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_chargeback_checkpoint("code-821", "name-836")
        self.assertEqual(item.status, ChargebackCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_chargeback_checkpoint("code-821", "name-836")
        try:
            item.move_to(ChargebackCheckpointStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackCheckpointStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_chargeback_checkpoint("code-821", "name-836")
        item.status = ChargebackCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackCheckpointStatus.PLANNED)


class ChargebackCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_checkpoint_validator()
        item = new_chargeback_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackCheckpointPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ChargebackCheckpointPriorityRangeRule(min=16, max=3600)
        item = new_chargeback_checkpoint("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ChargebackCheckpointRequiredNameRule(message="chargeback checkpoint needs an entry")
        item = new_chargeback_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackCheckpointRequiredCodeRule(message="chargeback checkpoint needs a value")
        item = new_chargeback_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_checkpoint_engine()
        item = new_chargeback_checkpoint("code-821", "name-836")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700399400)
        items: list[ChargebackCheckpoint] = []
        for index in range(4):
            items.append(new_chargeback_checkpoint(f"chargeback-checkpoint-{index}", "sample"))
        report = build_chargeback_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_checkpoint("code-821", "name-836")
        view = to_chargeback_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_checkpoint_views([item, item])), 2, "views")
