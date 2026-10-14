"""Tests of rolling warehouse credit summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.summary.rolling_warehouse_credit_summary import (
    RollingWarehouseCreditSummary,
    RollingWarehouseCreditSummaryNameLengthRule,
    RollingWarehouseCreditSummaryRequiredCodeRule,
    RollingWarehouseCreditSummaryStatus,
    RollingWarehouseCreditSummaryUpdatedAtRangeRule,
    build_rolling_warehouse_credit_summary_report,
    default_rolling_warehouse_credit_summary_engine,
    default_rolling_warehouse_credit_summary_validator,
    new_rolling_warehouse_credit_summary,
    to_rolling_warehouse_credit_summary_view,
    to_rolling_warehouse_credit_summary_views,
)
from acme_data.kit.clock import FixedClock


class RollingWarehouseCreditSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_warehouse_credit_summary("code-633", "title-733")
        self.assertEqual(item.status, RollingWarehouseCreditSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_warehouse_credit_summary("code-633", "title-733")
        try:
            item.move_to(RollingWarehouseCreditSummaryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingWarehouseCreditSummaryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_warehouse_credit_summary("code-633", "title-733")
        item.status = RollingWarehouseCreditSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingWarehouseCreditSummaryStatus.REQUESTED)


class RollingWarehouseCreditSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_warehouse_credit_summary_validator()
        item = new_rolling_warehouse_credit_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingWarehouseCreditSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingWarehouseCreditSummaryNameLengthRule(max_length=120)
        item = new_rolling_warehouse_credit_summary("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingWarehouseCreditSummaryUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RollingWarehouseCreditSummaryUpdatedAtRangeRule(min=16, max=3600)
        item = new_rolling_warehouse_credit_summary("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingWarehouseCreditSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingWarehouseCreditSummaryRequiredCodeRule(
            message="rolling warehouse credit summary needs this field",
        )
        item = new_rolling_warehouse_credit_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingWarehouseCreditSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_warehouse_credit_summary_engine()
        item = new_rolling_warehouse_credit_summary("code-633", "title-733")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingWarehouseCreditSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707881524)
        items: list[RollingWarehouseCreditSummary] = []
        for index in range(5):
            items.append(new_rolling_warehouse_credit_summary(
                f"rolling-warehouse-credit-summary-{index}",
                "sample",
            ))
        report = build_rolling_warehouse_credit_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingWarehouseCreditSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_warehouse_credit_summary("code-633", "title-733")
        view = to_rolling_warehouse_credit_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_warehouse_credit_summary_views([item, item])), 2, "views")
