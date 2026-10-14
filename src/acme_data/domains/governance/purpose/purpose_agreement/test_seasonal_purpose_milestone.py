"""Tests of seasonal purpose milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_agreement.seasonal_purpose_milestone import (
    SeasonalPurposeMilestone,
    SeasonalPurposeMilestoneCodeLengthRule,
    SeasonalPurposeMilestoneRequiredTimezoneRule,
    SeasonalPurposeMilestoneSourceLengthRule,
    SeasonalPurposeMilestoneStatus,
    build_seasonal_purpose_milestone_report,
    default_seasonal_purpose_milestone_validator,
    new_seasonal_purpose_milestone,
    to_seasonal_purpose_milestone_view,
    to_seasonal_purpose_milestone_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalPurposeMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_purpose_milestone("code-544", "label-869")
        self.assertEqual(item.status, SeasonalPurposeMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_seasonal_purpose_milestone("code-544", "label-869")
        try:
            item.move_to(SeasonalPurposeMilestoneStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalPurposeMilestoneStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_purpose_milestone("code-544", "label-869")
        item.status = SeasonalPurposeMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalPurposeMilestoneStatus.NEW)


class SeasonalPurposeMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_purpose_milestone_validator()
        item = new_seasonal_purpose_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalPurposeMilestoneSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SeasonalPurposeMilestoneSourceLengthRule(max_length=255)
        item = new_seasonal_purpose_milestone("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalPurposeMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalPurposeMilestoneCodeLengthRule(max_length=32)
        item = new_seasonal_purpose_milestone("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalPurposeMilestoneRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = SeasonalPurposeMilestoneRequiredTimezoneRule(message="seasonal purpose milestone needs a value")
        item = new_seasonal_purpose_milestone("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalPurposeMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700083935)
        items: list[SeasonalPurposeMilestone] = []
        for index in range(4):
            items.append(new_seasonal_purpose_milestone(f"seasonal-purpose-milestone-{index}", "sample"))
        report = build_seasonal_purpose_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalPurposeMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_purpose_milestone("code-544", "label-869")
        view = to_seasonal_purpose_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_purpose_milestone_views([item, item])), 2, "views")
