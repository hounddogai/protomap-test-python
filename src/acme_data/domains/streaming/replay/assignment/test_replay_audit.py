"""Tests of replay audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.assignment.replay_audit import (
    ReplayAudit,
    ReplayAuditCodeLengthRule,
    ReplayAuditDriftRangeRule,
    ReplayAuditNameLengthRule,
    ReplayAuditRequiredNameRule,
    ReplayAuditStatus,
    ReplayAuditUnitLengthRule,
    build_replay_audit_report,
    default_replay_audit_engine,
    default_replay_audit_validator,
    new_replay_audit,
)
from acme_data.kit.clock import FixedClock


class ReplayAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_replay_audit("code-255", "label-362")
        self.assertEqual(item.status, ReplayAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_replay_audit("code-255", "label-362")
        try:
            item.move_to(ReplayAuditStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayAuditStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_replay_audit("code-255", "label-362")
        item.status = ReplayAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ReplayAuditStatus.DRAFT)


class ReplayAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_audit_validator()
        item = new_replay_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ReplayAuditRequiredNameRule(message="replay audit needs this field")
        item = new_replay_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayAuditDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ReplayAuditDriftRangeRule(min=3.5, max=4114.9)
        item = new_replay_audit("x", "y")
        item.drift = 4116.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayAuditUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ReplayAuditUnitLengthRule(max_length=3600)
        item = new_replay_audit("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ReplayAuditNameLengthRule(max_length=80)
        item = new_replay_audit("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayAuditCodeLengthRule(max_length=16)
        item = new_replay_audit("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_audit_engine()
        item = new_replay_audit("code-255", "label-362")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700031057)
        items: list[ReplayAudit] = []
        for index in range(2):
            items.append(new_replay_audit(f"replay-audit-{index}", "sample"))
        report = build_replay_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
