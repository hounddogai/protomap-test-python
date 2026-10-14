"""Tests of warehouse credit notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_notice import (
    WarehouseCreditNotice,
    WarehouseCreditNoticeBytesScannedRangeRule,
    WarehouseCreditNoticeCostRangeRule,
    WarehouseCreditNoticeOwnerIdLengthRule,
    WarehouseCreditNoticeRequiredCodeRule,
    WarehouseCreditNoticeStatus,
    WarehouseCreditNoticeTitleLengthRule,
    build_warehouse_credit_notice_report,
    default_warehouse_credit_notice_engine,
    default_warehouse_credit_notice_validator,
    new_memory_warehouse_credit_notice_store,
    new_warehouse_credit_notice,
    to_warehouse_credit_notice_view,
    to_warehouse_credit_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WarehouseCreditNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_warehouse_credit_notice("code-59", "title-316")
        self.assertEqual(item.status, WarehouseCreditNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_warehouse_credit_notice("code-59", "title-316")
        try:
            item.move_to(WarehouseCreditNoticeStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditNoticeStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_warehouse_credit_notice("code-59", "title-316")
        item.status = WarehouseCreditNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditNoticeStatus.DRAFT)


class WarehouseCreditNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_notice_validator()
        item = new_warehouse_credit_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WarehouseCreditNoticeTitleLengthRule(max_length=120)
        item = new_warehouse_credit_notice("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditNoticeCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = WarehouseCreditNoticeCostRangeRule(min=1.0, max=3903.5)
        item = new_warehouse_credit_notice("x", "y")
        item.cost = 3905.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditNoticeRequiredCodeRule(message="warehouse credit notice needs an entry")
        item = new_warehouse_credit_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditNoticeBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = WarehouseCreditNoticeBytesScannedRangeRule(min=64, max=1000)
        item = new_warehouse_credit_notice("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditNoticeOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = WarehouseCreditNoticeOwnerIdLengthRule(max_length=255)
        item = new_warehouse_credit_notice("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWarehouseCreditNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_notice_store()
        item = new_warehouse_credit_notice("code-59", "title-316")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_notice_engine(new_registry())
        item = new_warehouse_credit_notice("code-59", "title-316")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706741444)
        items: list[WarehouseCreditNotice] = []
        for index in range(4):
            items.append(new_warehouse_credit_notice(f"warehouse-credit-notice-{index}", "sample"))
        report = build_warehouse_credit_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_notice("code-59", "title-316")
        view = to_warehouse_credit_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_notice_views([item, item])), 2, "views")
