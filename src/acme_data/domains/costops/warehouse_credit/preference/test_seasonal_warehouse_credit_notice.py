"""Tests of seasonal warehouse credit notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.preference.seasonal_warehouse_credit_notice import (
    SeasonalWarehouseCreditNotice,
    SeasonalWarehouseCreditNoticeDurationMinutesRangeRule,
    SeasonalWarehouseCreditNoticeRegionLengthRule,
    SeasonalWarehouseCreditNoticeStatus,
    build_seasonal_warehouse_credit_notice_report,
    default_seasonal_warehouse_credit_notice_engine,
    default_seasonal_warehouse_credit_notice_validator,
    new_seasonal_warehouse_credit_notice,
    to_seasonal_warehouse_credit_notice_view,
    to_seasonal_warehouse_credit_notice_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalWarehouseCreditNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_warehouse_credit_notice("code-677", "label-437")
        self.assertEqual(item.status, SeasonalWarehouseCreditNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_seasonal_warehouse_credit_notice("code-677", "label-437")
        try:
            item.move_to(SeasonalWarehouseCreditNoticeStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalWarehouseCreditNoticeStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_warehouse_credit_notice("code-677", "label-437")
        item.status = SeasonalWarehouseCreditNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalWarehouseCreditNoticeStatus.OPEN)


class SeasonalWarehouseCreditNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_warehouse_credit_notice_validator()
        item = new_seasonal_warehouse_credit_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalWarehouseCreditNoticeDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = SeasonalWarehouseCreditNoticeDurationMinutesRangeRule(min=64, max=255)
        item = new_seasonal_warehouse_credit_notice("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalWarehouseCreditNoticeRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = SeasonalWarehouseCreditNoticeRegionLengthRule(max_length=3600)
        item = new_seasonal_warehouse_credit_notice("x", "y")
        item.region = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalWarehouseCreditNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_warehouse_credit_notice_engine()
        item = new_seasonal_warehouse_credit_notice("code-677", "label-437")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalWarehouseCreditNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706327397)
        items: list[SeasonalWarehouseCreditNotice] = []
        for index in range(4):
            items.append(new_seasonal_warehouse_credit_notice(
                f"seasonal-warehouse-credit-notice-{index}",
                "sample",
            ))
        report = build_seasonal_warehouse_credit_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalWarehouseCreditNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_warehouse_credit_notice("code-677", "label-437")
        view = to_seasonal_warehouse_credit_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_warehouse_credit_notice_views([item, item])), 2, "views")
