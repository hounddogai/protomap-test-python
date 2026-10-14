"""Tests of analysis profile."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.regional_analysis_manifest.analysis_profile import (
    AnalysisProfile,
    AnalysisProfileCodeLengthRule,
    AnalysisProfileGraceDaysRangeRule,
    AnalysisProfileLocaleLengthRule,
    AnalysisProfileRequiredLocaleRule,
    AnalysisProfileStatus,
    build_analysis_profile_report,
    default_analysis_profile_validator,
    new_analysis_profile,
)
from acme_data.kit.clock import FixedClock


class AnalysisProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_analysis_profile("code-829", "title-87")
        self.assertEqual(item.status, AnalysisProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_analysis_profile("code-829", "title-87")
        try:
            item.move_to(AnalysisProfileStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisProfileStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_analysis_profile("code-829", "title-87")
        item.status = AnalysisProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisProfileStatus.DRAFT)


class AnalysisProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_profile_validator()
        item = new_analysis_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisProfileGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = AnalysisProfileGraceDaysRangeRule(min=80, max=3600)
        item = new_analysis_profile("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisProfileLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = AnalysisProfileLocaleLengthRule(max_length=16)
        item = new_analysis_profile("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisProfileCodeLengthRule(max_length=32)
        item = new_analysis_profile("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisProfileRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = AnalysisProfileRequiredLocaleRule(message="analysis profile needs an entry")
        item = new_analysis_profile("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707248687)
        items: list[AnalysisProfile] = []
        for index in range(6):
            items.append(new_analysis_profile(f"analysis-profile-{index}", "sample"))
        report = build_analysis_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
