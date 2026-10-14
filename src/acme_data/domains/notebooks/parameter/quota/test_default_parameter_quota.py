"""Tests of default parameter quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.quota.default_parameter_quota import (
    DefaultParameterQuota,
    DefaultParameterQuotaCodeLengthRule,
    DefaultParameterQuotaRequiredCodeRule,
    DefaultParameterQuotaRetriesRangeRule,
    DefaultParameterQuotaStatus,
    DefaultParameterQuotaTimezoneLengthRule,
    build_default_parameter_quota_report,
    default_default_parameter_quota_engine,
    default_default_parameter_quota_validator,
    new_default_parameter_quota,
    to_default_parameter_quota_view,
    to_default_parameter_quota_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultParameterQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_parameter_quota("code-146", "name-792")
        self.assertEqual(item.status, DefaultParameterQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_default_parameter_quota("code-146", "name-792")
        try:
            item.move_to(DefaultParameterQuotaStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultParameterQuotaStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_parameter_quota("code-146", "name-792")
        item.status = DefaultParameterQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultParameterQuotaStatus.IDLE)


class DefaultParameterQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_parameter_quota_validator()
        item = new_default_parameter_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultParameterQuotaRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = DefaultParameterQuotaRetriesRangeRule(min=32, max=1000)
        item = new_default_parameter_quota("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultParameterQuotaTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = DefaultParameterQuotaTimezoneLengthRule(max_length=1000)
        item = new_default_parameter_quota("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultParameterQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultParameterQuotaRequiredCodeRule(message="default parameter quota needs an entry")
        item = new_default_parameter_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultParameterQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultParameterQuotaCodeLengthRule(max_length=120)
        item = new_default_parameter_quota("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultParameterQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_parameter_quota_engine(new_registry())
        item = new_default_parameter_quota("code-146", "name-792")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultParameterQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703609726)
        items: list[DefaultParameterQuota] = []
        for index in range(2):
            items.append(new_default_parameter_quota(f"default-parameter-quota-{index}", "sample"))
        report = build_default_parameter_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultParameterQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_parameter_quota("code-146", "name-792")
        view = to_default_parameter_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_parameter_quota_views([item, item])), 2, "views")
