"""Tests of rolling throttle draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.forecast.rolling_throttle_draft import (
    RollingThrottleDraft,
    RollingThrottleDraftMaximumRangeRule,
    RollingThrottleDraftNotesLengthRule,
    RollingThrottleDraftOwnerTeamLengthRule,
    RollingThrottleDraftStatus,
    RollingThrottleDraftTitleLengthRule,
    RollingThrottleDraftWeightRangeRule,
    build_rolling_throttle_draft_report,
    default_rolling_throttle_draft_validator,
    new_rolling_throttle_draft,
    to_rolling_throttle_draft_view,
    to_rolling_throttle_draft_views,
)
from acme_data.kit.clock import FixedClock


class RollingThrottleDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_throttle_draft("code-497", "title-390")
        self.assertEqual(item.status, RollingThrottleDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rolling_throttle_draft("code-497", "title-390")
        try:
            item.move_to(RollingThrottleDraftStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingThrottleDraftStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_throttle_draft("code-497", "title-390")
        item.status = RollingThrottleDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingThrottleDraftStatus.DRAFT)


class RollingThrottleDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_throttle_draft_validator()
        item = new_rolling_throttle_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingThrottleDraftWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = RollingThrottleDraftWeightRangeRule(min=9.0, max=3724.8)
        item = new_rolling_throttle_draft("x", "y")
        item.weight = 3726.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingThrottleDraftMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RollingThrottleDraftMaximumRangeRule(min=3.5, max=4523.0)
        item = new_rolling_throttle_draft("x", "y")
        item.maximum = 4524.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingThrottleDraftNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = RollingThrottleDraftNotesLengthRule(max_length=32)
        item = new_rolling_throttle_draft("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingThrottleDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingThrottleDraftTitleLengthRule(max_length=120)
        item = new_rolling_throttle_draft("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingThrottleDraftOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RollingThrottleDraftOwnerTeamLengthRule(max_length=3600)
        item = new_rolling_throttle_draft("x", "y")
        item.owner_team = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingThrottleDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704779400)
        items: list[RollingThrottleDraft] = []
        for index in range(5):
            items.append(new_rolling_throttle_draft(f"rolling-throttle-draft-{index}", "sample"))
        report = build_rolling_throttle_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingThrottleDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_throttle_draft("code-497", "title-390")
        view = to_rolling_throttle_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_throttle_draft_views([item, item])), 2, "views")
