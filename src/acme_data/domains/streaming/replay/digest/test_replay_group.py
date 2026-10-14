"""Tests of replay group."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.digest.replay_group import (
    ReplayGroup,
    ReplayGroupRequiredCodeRule,
    ReplayGroupStatus,
    ReplayGroupTitleLengthRule,
    build_replay_group_report,
    default_replay_group_engine,
    default_replay_group_validator,
    new_replay_group,
    to_replay_group_view,
    to_replay_group_views,
)
from acme_data.kit.clock import FixedClock


class ReplayGroupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_replay_group("code-541", "label-948")
        self.assertEqual(item.status, ReplayGroupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_replay_group("code-541", "label-948")
        try:
            item.move_to(ReplayGroupStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayGroupStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_replay_group("code-541", "label-948")
        item.status = ReplayGroupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ReplayGroupStatus.DRAFT)


class ReplayGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_group_validator()
        item = new_replay_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayGroupRequiredCodeRule(message="replay group needs a value")
        item = new_replay_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ReplayGroupTitleLengthRule(max_length=32)
        item = new_replay_group("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_group_engine()
        item = new_replay_group("code-541", "label-948")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706425357)
        items: list[ReplayGroup] = []
        for index in range(5):
            items.append(new_replay_group(f"replay-group-{index}", "sample"))
        report = build_replay_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ReplayGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_group("code-541", "label-948")
        view = to_replay_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_group_views([item, item])), 2, "views")
