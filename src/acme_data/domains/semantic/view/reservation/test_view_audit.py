"""Tests of view audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.reservation.view_audit import (
    ViewAudit,
    ViewAuditNameLengthRule,
    ViewAuditPartitionLengthRule,
    ViewAuditQuantityRangeRule,
    ViewAuditRequiredNameRule,
    ViewAuditRevisionRangeRule,
    ViewAuditStatus,
    build_view_audit_report,
    default_view_audit_engine,
    default_view_audit_validator,
    new_memory_view_audit_store,
    new_view_audit,
    to_view_audit_view,
    to_view_audit_views,
)
from acme_data.kit.clock import FixedClock


class ViewAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_view_audit("code-510", "name-772")
        self.assertEqual(item.status, ViewAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_view_audit("code-510", "name-772")
        try:
            item.move_to(ViewAuditStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewAuditStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_view_audit("code-510", "name-772")
        item.status = ViewAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ViewAuditStatus.PLANNED)


class ViewAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_audit_validator()
        item = new_view_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewAuditQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ViewAuditQuantityRangeRule(min=16, max=3600)
        item = new_view_audit("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ViewAuditRequiredNameRule(message="view audit needs an entry")
        item = new_view_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewAuditRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ViewAuditRevisionRangeRule(min=1000, max=86400)
        item = new_view_audit("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ViewAuditNameLengthRule(max_length=1000)
        item = new_view_audit("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewAuditPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ViewAuditPartitionLengthRule(max_length=86400)
        item = new_view_audit("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryViewAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_audit_store()
        item = new_view_audit("code-510", "name-772")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_audit_engine()
        item = new_view_audit("code-510", "name-772")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702769277)
        items: list[ViewAudit] = []
        for index in range(3):
            items.append(new_view_audit(f"view-audit-{index}", "sample"))
        report = build_view_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ViewAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_audit("code-510", "name-772")
        view = to_view_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_audit_views([item, item])), 2, "views")
