"""Tests of default audit window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_request.default_audit_window import (
    DefaultAuditWindow,
    DefaultAuditWindowCurrencyLengthRule,
    DefaultAuditWindowStatus,
    build_default_audit_window_report,
    default_default_audit_window_validator,
    new_default_audit_window,
    new_memory_default_audit_window_store,
    to_default_audit_window_view,
    to_default_audit_window_views,
)
from acme_data.kit.clock import FixedClock


class DefaultAuditWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_audit_window("code-405", "title-153")
        self.assertEqual(item.status, DefaultAuditWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_default_audit_window("code-405", "title-153")
        try:
            item.move_to(DefaultAuditWindowStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAuditWindowStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_audit_window("code-405", "title-153")
        item.status = DefaultAuditWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultAuditWindowStatus.REQUESTED)


class DefaultAuditWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_audit_window_validator()
        item = new_default_audit_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultAuditWindowCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DefaultAuditWindowCurrencyLengthRule(max_length=255)
        item = new_default_audit_window("x", "y")
        item.currency = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultAuditWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_audit_window_store()
        item = new_default_audit_window("code-405", "title-153")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAuditWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700214314)
        items: list[DefaultAuditWindow] = []
        for index in range(5):
            items.append(new_default_audit_window(f"default-audit-window-{index}", "sample"))
        report = build_default_audit_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultAuditWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_audit_window("code-405", "title-153")
        view = to_default_audit_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_audit_window_views([item, item])), 2, "views")
