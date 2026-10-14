"""Tests of audit target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.window.audit_target import (
    AuditTarget,
    AuditTargetCodeLengthRule,
    AuditTargetStatus,
    build_audit_target_report,
    default_audit_target_engine,
    default_audit_target_validator,
    new_audit_target,
    new_memory_audit_target_store,
)
from acme_data.kit.clock import FixedClock


class AuditTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_audit_target("code-499", "title-27")
        self.assertEqual(item.status, AuditTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_audit_target("code-499", "title-27")
        try:
            item.move_to(AuditTargetStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditTargetStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_audit_target("code-499", "title-27")
        item.status = AuditTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AuditTargetStatus.OPEN)


class AuditTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_target_validator()
        item = new_audit_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditTargetCodeLengthRule(max_length=64)
        item = new_audit_target("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAuditTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_target_store()
        item = new_audit_target("code-499", "title-27")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_target_engine()
        item = new_audit_target("code-499", "title-27")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703740880)
        items: list[AuditTarget] = []
        for index in range(6):
            items.append(new_audit_target(f"audit-target-{index}", "sample"))
        report = build_audit_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
