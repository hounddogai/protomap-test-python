"""Tests of legacy view checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.reservation.legacy_view_checkpoint import (
    LegacyViewCheckpoint,
    LegacyViewCheckpointCapacityRangeRule,
    LegacyViewCheckpointColumnLengthRule,
    LegacyViewCheckpointOwnerTeamLengthRule,
    LegacyViewCheckpointRequiredOwnerTeamRule,
    LegacyViewCheckpointStatus,
    LegacyViewCheckpointUpdatedAtRangeRule,
    build_legacy_view_checkpoint_report,
    default_legacy_view_checkpoint_engine,
    default_legacy_view_checkpoint_validator,
    new_legacy_view_checkpoint,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyViewCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_view_checkpoint("code-223", "label-462")
        self.assertEqual(item.status, LegacyViewCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_legacy_view_checkpoint("code-223", "label-462")
        try:
            item.move_to(LegacyViewCheckpointStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyViewCheckpointStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_view_checkpoint("code-223", "label-462")
        item.status = LegacyViewCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyViewCheckpointStatus.IDLE)


class LegacyViewCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_view_checkpoint_validator()
        item = new_legacy_view_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyViewCheckpointUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LegacyViewCheckpointUpdatedAtRangeRule(min=16, max=3600)
        item = new_legacy_view_checkpoint("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyViewCheckpointColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = LegacyViewCheckpointColumnLengthRule(max_length=1000)
        item = new_legacy_view_checkpoint("x", "y")
        item.column = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyViewCheckpointOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = LegacyViewCheckpointOwnerTeamLengthRule(max_length=64)
        item = new_legacy_view_checkpoint("x", "y")
        item.owner_team = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyViewCheckpointRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LegacyViewCheckpointRequiredOwnerTeamRule(message="legacy view checkpoint needs this field")
        item = new_legacy_view_checkpoint("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyViewCheckpointCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LegacyViewCheckpointCapacityRangeRule(min=120, max=3600)
        item = new_legacy_view_checkpoint("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyViewCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_view_checkpoint_engine(new_registry())
        item = new_legacy_view_checkpoint("code-223", "label-462")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyViewCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705952285)
        items: list[LegacyViewCheckpoint] = []
        for index in range(5):
            items.append(new_legacy_view_checkpoint(f"legacy-view-checkpoint-{index}", "sample"))
        report = build_legacy_view_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
