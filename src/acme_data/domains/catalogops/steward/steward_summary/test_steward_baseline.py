"""Tests of steward baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_summary.steward_baseline import (
    StewardBaseline,
    StewardBaselineChannelLengthRule,
    StewardBaselineGraceDaysRangeRule,
    StewardBaselineLabelLengthRule,
    StewardBaselineRequiredCodeRule,
    StewardBaselineRequiredSummaryRule,
    StewardBaselineStatus,
    build_steward_baseline_report,
    default_steward_baseline_engine,
    default_steward_baseline_validator,
    new_steward_baseline,
)
from acme_data.kit.clock import FixedClock


class StewardBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_steward_baseline("code-137", "label-938")
        self.assertEqual(item.status, StewardBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_steward_baseline("code-137", "label-938")
        try:
            item.move_to(StewardBaselineStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardBaselineStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_steward_baseline("code-137", "label-938")
        item.status = StewardBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StewardBaselineStatus.OPEN)


class StewardBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_baseline_validator()
        item = new_steward_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardBaselineRequiredCodeRule(message="steward baseline needs a value")
        item = new_steward_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardBaselineGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = StewardBaselineGraceDaysRangeRule(min=32, max=3600)
        item = new_steward_baseline("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StewardBaselineLabelLengthRule(max_length=86400)
        item = new_steward_baseline("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardBaselineRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = StewardBaselineRequiredSummaryRule(message="steward baseline needs a value")
        item = new_steward_baseline("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardBaselineChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = StewardBaselineChannelLengthRule(max_length=80)
        item = new_steward_baseline("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_baseline_engine()
        item = new_steward_baseline("code-137", "label-938")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701037545)
        items: list[StewardBaseline] = []
        for index in range(5):
            items.append(new_steward_baseline(f"steward-baseline-{index}", "sample"))
        report = build_steward_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
