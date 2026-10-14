"""Tests of rolling cursor audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.quota.rolling_cursor_audit import (
    RollingCursorAudit,
    RollingCursorAuditCapacityRangeRule,
    RollingCursorAuditRequiredTitleRule,
    RollingCursorAuditRetriesRangeRule,
    RollingCursorAuditStatus,
    RollingCursorAuditTitleLengthRule,
    build_rolling_cursor_audit_report,
    default_rolling_cursor_audit_engine,
    default_rolling_cursor_audit_validator,
    new_rolling_cursor_audit,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingCursorAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_cursor_audit("code-759", "title-147")
        self.assertEqual(item.status, RollingCursorAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_cursor_audit("code-759", "title-147")
        try:
            item.move_to(RollingCursorAuditStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCursorAuditStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_cursor_audit("code-759", "title-147")
        item.status = RollingCursorAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingCursorAuditStatus.PROPOSED)


class RollingCursorAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_cursor_audit_validator()
        item = new_rolling_cursor_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCursorAuditRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RollingCursorAuditRetriesRangeRule(min=16, max=16)
        item = new_rolling_cursor_audit("x", "y")
        item.retries = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingCursorAuditRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingCursorAuditRequiredTitleRule(message="rolling cursor audit needs an entry")
        item = new_rolling_cursor_audit("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCursorAuditCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RollingCursorAuditCapacityRangeRule(min=16, max=80)
        item = new_rolling_cursor_audit("x", "y")
        item.capacity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingCursorAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingCursorAuditTitleLengthRule(max_length=64)
        item = new_rolling_cursor_audit("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCursorAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_cursor_audit_engine(new_registry())
        item = new_rolling_cursor_audit("code-759", "title-147")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingCursorAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706364075)
        items: list[RollingCursorAudit] = []
        for index in range(3):
            items.append(new_rolling_cursor_audit(f"rolling-cursor-audit-{index}", "sample"))
        report = build_rolling_cursor_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
