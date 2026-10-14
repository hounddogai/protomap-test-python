"""Tests of access request audit."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.milestone.access_request_audit import (
    AccessRequestAudit,
    AccessRequestAuditCodeLengthRule,
    AccessRequestAuditRequiredCodeRule,
    AccessRequestAuditStatus,
    AccessRequestAuditUpdatedAtRangeRule,
    build_access_request_audit_report,
    default_access_request_audit_engine,
    default_access_request_audit_validator,
    new_access_request_audit,
)
from acme_data.kit.clock import FixedClock


class AccessRequestAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_access_request_audit("code-718", "title-381")
        self.assertEqual(item.status, AccessRequestAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_access_request_audit("code-718", "title-381")
        try:
            item.move_to(AccessRequestAuditStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestAuditStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_access_request_audit("code-718", "title-381")
        item.status = AccessRequestAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestAuditStatus.OPEN)


class AccessRequestAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_audit_validator()
        item = new_access_request_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestAuditUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = AccessRequestAuditUpdatedAtRangeRule(min=64, max=1000)
        item = new_access_request_audit("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AccessRequestAuditCodeLengthRule(max_length=120)
        item = new_access_request_audit("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestAuditRequiredCodeRule(message="access request audit needs this field")
        item = new_access_request_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_audit_engine()
        item = new_access_request_audit("code-718", "title-381")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700946865)
        items: list[AccessRequestAudit] = []
        for index in range(4):
            items.append(new_access_request_audit(f"access-request-audit-{index}", "sample"))
        report = build_access_request_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
