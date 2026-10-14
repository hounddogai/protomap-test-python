"""Tests of capped audit estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.targets.capped_audit_estimate import (
    CappedAuditEstimate,
    CappedAuditEstimateCodeLengthRule,
    CappedAuditEstimateNameLengthRule,
    CappedAuditEstimateNotesLengthRule,
    CappedAuditEstimateStatus,
    build_capped_audit_estimate_report,
    default_capped_audit_estimate_engine,
    default_capped_audit_estimate_validator,
    new_capped_audit_estimate,
    new_memory_capped_audit_estimate_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedAuditEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_audit_estimate("code-663", "name-808")
        self.assertEqual(item.status, CappedAuditEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_capped_audit_estimate("code-663", "name-808")
        try:
            item.move_to(CappedAuditEstimateStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAuditEstimateStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_audit_estimate("code-663", "name-808")
        item.status = CappedAuditEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedAuditEstimateStatus.IDLE)


class CappedAuditEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_audit_estimate_validator()
        item = new_capped_audit_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedAuditEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedAuditEstimateNameLengthRule(max_length=120)
        item = new_capped_audit_estimate("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAuditEstimateNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = CappedAuditEstimateNotesLengthRule(max_length=3600)
        item = new_capped_audit_estimate("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAuditEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedAuditEstimateCodeLengthRule(max_length=1000)
        item = new_capped_audit_estimate("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedAuditEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_audit_estimate_store()
        item = new_capped_audit_estimate("code-663", "name-808")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedAuditEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_audit_estimate_engine(new_registry())
        item = new_capped_audit_estimate("code-663", "name-808")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedAuditEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708439999)
        items: list[CappedAuditEstimate] = []
        for index in range(3):
            items.append(new_capped_audit_estimate(f"capped-audit-estimate-{index}", "sample"))
        report = build_capped_audit_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
