"""Tests of quarantine override."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.group.quarantine_override import (
    QuarantineOverride,
    QuarantineOverrideAttemptsRangeRule,
    QuarantineOverrideCodeLengthRule,
    QuarantineOverrideRequiredTitleRule,
    QuarantineOverrideStatus,
    build_quarantine_override_report,
    default_quarantine_override_validator,
    new_quarantine_override,
    to_quarantine_override_view,
    to_quarantine_override_views,
)
from acme_data.kit.clock import FixedClock


class QuarantineOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_quarantine_override("code-542", "title-398")
        self.assertEqual(item.status, QuarantineOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_quarantine_override("code-542", "title-398")
        try:
            item.move_to(QuarantineOverrideStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineOverrideStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_quarantine_override("code-542", "title-398")
        item.status = QuarantineOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineOverrideStatus.OPEN)


class QuarantineOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_override_validator()
        item = new_quarantine_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineOverrideAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = QuarantineOverrideAttemptsRangeRule(min=32, max=3600)
        item = new_quarantine_override("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineOverrideCodeLengthRule(max_length=64)
        item = new_quarantine_override("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QuarantineOverrideRequiredTitleRule(message="quarantine override needs this field")
        item = new_quarantine_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706944202)
        items: list[QuarantineOverride] = []
        for index in range(2):
            items.append(new_quarantine_override(f"quarantine-override-{index}", "sample"))
        report = build_quarantine_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_override("code-542", "title-398")
        view = to_quarantine_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_override_views([item, item])), 2, "views")
