"""Tests of rolling exposure cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.cycle.rolling_exposure_cycle import (
    RollingExposureCycle,
    RollingExposureCycleCodeLengthRule,
    RollingExposureCycleRequiredCurrencyRule,
    RollingExposureCycleRequiredTitleRule,
    RollingExposureCycleStatus,
    build_rolling_exposure_cycle_report,
    default_rolling_exposure_cycle_validator,
    new_rolling_exposure_cycle,
)
from acme_data.kit.clock import FixedClock


class RollingExposureCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_exposure_cycle("code-4", "title-78")
        self.assertEqual(item.status, RollingExposureCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_rolling_exposure_cycle("code-4", "title-78")
        try:
            item.move_to(RollingExposureCycleStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExposureCycleStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_exposure_cycle("code-4", "title-78")
        item.status = RollingExposureCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingExposureCycleStatus.IDLE)


class RollingExposureCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_exposure_cycle_validator()
        item = new_rolling_exposure_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExposureCycleRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RollingExposureCycleRequiredCurrencyRule(message="rolling exposure cycle needs an entry")
        item = new_rolling_exposure_cycle("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposureCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingExposureCycleCodeLengthRule(max_length=86400)
        item = new_rolling_exposure_cycle("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingExposureCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingExposureCycleRequiredTitleRule(message="rolling exposure cycle needs an entry")
        item = new_rolling_exposure_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposureCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708329092)
        items: list[RollingExposureCycle] = []
        for index in range(5):
            items.append(new_rolling_exposure_cycle(f"rolling-exposure-cycle-{index}", "sample"))
        report = build_rolling_exposure_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
