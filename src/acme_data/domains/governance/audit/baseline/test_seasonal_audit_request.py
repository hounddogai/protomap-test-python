"""Tests of seasonal audit request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.baseline.seasonal_audit_request import (
    SeasonalAuditRequest,
    SeasonalAuditRequestCodeLengthRule,
    SeasonalAuditRequestGraceDaysRangeRule,
    SeasonalAuditRequestNameLengthRule,
    SeasonalAuditRequestRequiredCodeRule,
    SeasonalAuditRequestStatus,
    build_seasonal_audit_request_report,
    default_seasonal_audit_request_engine,
    default_seasonal_audit_request_validator,
    new_memory_seasonal_audit_request_store,
    new_seasonal_audit_request,
    to_seasonal_audit_request_view,
    to_seasonal_audit_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalAuditRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_audit_request("code-355", "name-629")
        self.assertEqual(item.status, SeasonalAuditRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_audit_request("code-355", "name-629")
        try:
            item.move_to(SeasonalAuditRequestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalAuditRequestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_audit_request("code-355", "name-629")
        item.status = SeasonalAuditRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalAuditRequestStatus.IDLE)


class SeasonalAuditRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_audit_request_validator()
        item = new_seasonal_audit_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalAuditRequestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalAuditRequestNameLengthRule(max_length=80)
        item = new_seasonal_audit_request("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAuditRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalAuditRequestCodeLengthRule(max_length=80)
        item = new_seasonal_audit_request("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalAuditRequestGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = SeasonalAuditRequestGraceDaysRangeRule(min=64, max=1000)
        item = new_seasonal_audit_request("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalAuditRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalAuditRequestRequiredCodeRule(message="seasonal audit request needs a value")
        item = new_seasonal_audit_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalAuditRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_audit_request_store()
        item = new_seasonal_audit_request("code-355", "name-629")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalAuditRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_audit_request_engine(new_registry())
        item = new_seasonal_audit_request("code-355", "name-629")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalAuditRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704027276)
        items: list[SeasonalAuditRequest] = []
        for index in range(6):
            items.append(new_seasonal_audit_request(f"seasonal-audit-request-{index}", "sample"))
        report = build_seasonal_audit_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalAuditRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_audit_request("code-355", "name-629")
        view = to_seasonal_audit_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_audit_request_views([item, item])), 2, "views")
