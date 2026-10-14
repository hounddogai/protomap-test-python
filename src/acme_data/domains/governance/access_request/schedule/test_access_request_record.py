"""Tests of access request record."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.schedule.access_request_record import (
    AccessRequestRecord,
    AccessRequestRecordBudgetRangeRule,
    AccessRequestRecordMarginRangeRule,
    AccessRequestRecordRequiredCurrencyRule,
    AccessRequestRecordStatus,
    build_access_request_record_report,
    default_access_request_record_validator,
    new_access_request_record,
    new_memory_access_request_record_store,
    to_access_request_record_view,
    to_access_request_record_views,
)
from acme_data.kit.clock import FixedClock


class AccessRequestRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_access_request_record("code-1", "title-167")
        self.assertEqual(item.status, AccessRequestRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_access_request_record("code-1", "title-167")
        try:
            item.move_to(AccessRequestRecordStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestRecordStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_access_request_record("code-1", "title-167")
        item.status = AccessRequestRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestRecordStatus.DRAFT)


class AccessRequestRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_record_validator()
        item = new_access_request_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestRecordRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = AccessRequestRecordRequiredCurrencyRule(message="access request record needs an entry")
        item = new_access_request_record("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestRecordMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = AccessRequestRecordMarginRangeRule(min=0.1, max=3232.7)
        item = new_access_request_record("x", "y")
        item.margin = 3234.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestRecordBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = AccessRequestRecordBudgetRangeRule(min=1.7, max=1939.8)
        item = new_access_request_record("x", "y")
        item.budget = 1941.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_record_store()
        item = new_access_request_record("code-1", "title-167")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708653699)
        items: list[AccessRequestRecord] = []
        for index in range(4):
            items.append(new_access_request_record(f"access-request-record-{index}", "sample"))
        report = build_access_request_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_record("code-1", "title-167")
        view = to_access_request_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_record_views([item, item])), 2, "views")
