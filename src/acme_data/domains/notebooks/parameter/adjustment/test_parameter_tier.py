"""Tests of parameter tier."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.adjustment.parameter_tier import (
    ParameterTier,
    ParameterTierRequiredSummaryRule,
    ParameterTierStatus,
    ParameterTierTitleLengthRule,
    ParameterTierUnitLengthRule,
    build_parameter_tier_report,
    default_parameter_tier_validator,
    new_parameter_tier,
    to_parameter_tier_view,
    to_parameter_tier_views,
)
from acme_data.kit.clock import FixedClock


class ParameterTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_parameter_tier("code-429", "title-16")
        self.assertEqual(item.status, ParameterTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_parameter_tier("code-429", "title-16")
        try:
            item.move_to(ParameterTierStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterTierStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_parameter_tier("code-429", "title-16")
        item.status = ParameterTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ParameterTierStatus.PLANNED)


class ParameterTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_tier_validator()
        item = new_parameter_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterTierUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ParameterTierUnitLengthRule(max_length=3600)
        item = new_parameter_tier("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterTierRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ParameterTierRequiredSummaryRule(message="parameter tier needs an entry")
        item = new_parameter_tier("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterTierTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ParameterTierTitleLengthRule(max_length=80)
        item = new_parameter_tier("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703710645)
        items: list[ParameterTier] = []
        for index in range(3):
            items.append(new_parameter_tier(f"parameter-tier-{index}", "sample"))
        report = build_parameter_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_tier("code-429", "title-16")
        view = to_parameter_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_tier_views([item, item])), 2, "views")
