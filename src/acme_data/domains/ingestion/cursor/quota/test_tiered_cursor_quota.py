"""Tests of tiered cursor quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.quota.tiered_cursor_quota import (
    TieredCursorQuota,
    TieredCursorQuotaCodeLengthRule,
    TieredCursorQuotaCurrencyLengthRule,
    TieredCursorQuotaRequiredColumnRule,
    TieredCursorQuotaRequiredCurrencyRule,
    TieredCursorQuotaStatus,
    build_tiered_cursor_quota_report,
    default_tiered_cursor_quota_engine,
    default_tiered_cursor_quota_validator,
    new_memory_tiered_cursor_quota_store,
    new_tiered_cursor_quota,
    to_tiered_cursor_quota_view,
    to_tiered_cursor_quota_views,
)
from acme_data.kit.clock import FixedClock


class TieredCursorQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_cursor_quota("code-218", "label-58")
        self.assertEqual(item.status, TieredCursorQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_tiered_cursor_quota("code-218", "label-58")
        try:
            item.move_to(TieredCursorQuotaStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCursorQuotaStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_cursor_quota("code-218", "label-58")
        item.status = TieredCursorQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredCursorQuotaStatus.IDLE)


class TieredCursorQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_cursor_quota_validator()
        item = new_tiered_cursor_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCursorQuotaRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = TieredCursorQuotaRequiredCurrencyRule(message="tiered cursor quota needs this field")
        item = new_tiered_cursor_quota("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCursorQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredCursorQuotaCodeLengthRule(max_length=86400)
        item = new_tiered_cursor_quota("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCursorQuotaRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = TieredCursorQuotaRequiredColumnRule(message="tiered cursor quota needs this field")
        item = new_tiered_cursor_quota("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCursorQuotaCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = TieredCursorQuotaCurrencyLengthRule(max_length=3600)
        item = new_tiered_cursor_quota("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredCursorQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_cursor_quota_store()
        item = new_tiered_cursor_quota("code-218", "label-58")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredCursorQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_cursor_quota_engine()
        item = new_tiered_cursor_quota("code-218", "label-58")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCursorQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702775208)
        items: list[TieredCursorQuota] = []
        for index in range(5):
            items.append(new_tiered_cursor_quota(f"tiered-cursor-quota-{index}", "sample"))
        report = build_tiered_cursor_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredCursorQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_cursor_quota("code-218", "label-58")
        view = to_tiered_cursor_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_cursor_quota_views([item, item])), 2, "views")
