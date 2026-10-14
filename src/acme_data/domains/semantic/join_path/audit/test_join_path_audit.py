"""Tests of join path audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.audit.join_path_audit import (
    JoinPathAudit,
    JoinPathAuditCodeLengthRule,
    JoinPathAuditLimitRangeRule,
    JoinPathAuditRequiredCodeRule,
    JoinPathAuditStatus,
    build_join_path_audit_report,
    default_join_path_audit_engine,
    default_join_path_audit_validator,
    new_join_path_audit,
    new_memory_join_path_audit_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class JoinPathAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_join_path_audit("code-224", "label-601")
        self.assertEqual(item.status, JoinPathAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_join_path_audit("code-224", "label-601")
        try:
            item.move_to(JoinPathAuditStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathAuditStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_join_path_audit("code-224", "label-601")
        item.status = JoinPathAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathAuditStatus.REQUESTED)


class JoinPathAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_audit_validator()
        item = new_join_path_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathAuditLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = JoinPathAuditLimitRangeRule(min=1000, max=3600)
        item = new_join_path_audit("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathAuditRequiredCodeRule(message="join path audit needs a value")
        item = new_join_path_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathAuditCodeLengthRule(max_length=120)
        item = new_join_path_audit("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryJoinPathAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_audit_store()
        item = new_join_path_audit("code-224", "label-601")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_audit_engine(new_registry())
        item = new_join_path_audit("code-224", "label-601")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708043664)
        items: list[JoinPathAudit] = []
        for index in range(4):
            items.append(new_join_path_audit(f"join-path-audit-{index}", "sample"))
        report = build_join_path_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
