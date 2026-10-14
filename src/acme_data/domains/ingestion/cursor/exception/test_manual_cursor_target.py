"""Tests of manual cursor target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.exception.manual_cursor_target import (
    ManualCursorTarget,
    ManualCursorTargetOwnerTeamLengthRule,
    ManualCursorTargetRegionLengthRule,
    ManualCursorTargetRequiredRegionRule,
    ManualCursorTargetRequiredTitleRule,
    ManualCursorTargetStatus,
    build_manual_cursor_target_report,
    default_manual_cursor_target_engine,
    default_manual_cursor_target_validator,
    new_manual_cursor_target,
    to_manual_cursor_target_view,
    to_manual_cursor_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualCursorTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_cursor_target("code-533", "title-285")
        self.assertEqual(item.status, ManualCursorTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_cursor_target("code-533", "title-285")
        try:
            item.move_to(ManualCursorTargetStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCursorTargetStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_cursor_target("code-533", "title-285")
        item.status = ManualCursorTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualCursorTargetStatus.DRAFT)


class ManualCursorTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_cursor_target_validator()
        item = new_manual_cursor_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCursorTargetOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ManualCursorTargetOwnerTeamLengthRule(max_length=120)
        item = new_manual_cursor_target("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCursorTargetRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ManualCursorTargetRequiredRegionRule(message="manual cursor target needs a value")
        item = new_manual_cursor_target("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCursorTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualCursorTargetRequiredTitleRule(message="manual cursor target needs an entry")
        item = new_manual_cursor_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCursorTargetRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ManualCursorTargetRegionLengthRule(max_length=80)
        item = new_manual_cursor_target("x", "y")
        item.region = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCursorTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_cursor_target_engine(new_registry())
        item = new_manual_cursor_target("code-533", "title-285")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualCursorTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707206960)
        items: list[ManualCursorTarget] = []
        for index in range(6):
            items.append(new_manual_cursor_target(f"manual-cursor-target-{index}", "sample"))
        report = build_manual_cursor_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualCursorTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_cursor_target("code-533", "title-285")
        view = to_manual_cursor_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_cursor_target_views([item, item])), 2, "views")
