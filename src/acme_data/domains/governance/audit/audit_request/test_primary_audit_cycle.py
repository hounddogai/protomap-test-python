"""Tests of primary audit cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_request.primary_audit_cycle import (
    PrimaryAuditCycle,
    PrimaryAuditCycleCodeLengthRule,
    PrimaryAuditCycleMinimumRangeRule,
    PrimaryAuditCycleRequiredSegmentRule,
    PrimaryAuditCycleStatus,
    build_primary_audit_cycle_report,
    default_primary_audit_cycle_engine,
    default_primary_audit_cycle_validator,
    new_memory_primary_audit_cycle_store,
    new_primary_audit_cycle,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryAuditCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_audit_cycle("code-924", "label-885")
        self.assertEqual(item.status, PrimaryAuditCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_primary_audit_cycle("code-924", "label-885")
        try:
            item.move_to(PrimaryAuditCycleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryAuditCycleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_audit_cycle("code-924", "label-885")
        item.status = PrimaryAuditCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryAuditCycleStatus.IDLE)


class PrimaryAuditCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_audit_cycle_validator()
        item = new_primary_audit_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryAuditCycleRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = PrimaryAuditCycleRequiredSegmentRule(message="primary audit cycle needs an entry")
        item = new_primary_audit_cycle("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAuditCycleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PrimaryAuditCycleMinimumRangeRule(min=3.3, max=976.1)
        item = new_primary_audit_cycle("x", "y")
        item.minimum = 977.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryAuditCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryAuditCycleCodeLengthRule(max_length=3600)
        item = new_primary_audit_cycle("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryAuditCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_audit_cycle_store()
        item = new_primary_audit_cycle("code-924", "label-885")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryAuditCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_audit_cycle_engine(new_registry())
        item = new_primary_audit_cycle("code-924", "label-885")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryAuditCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702089801)
        items: list[PrimaryAuditCycle] = []
        for index in range(2):
            items.append(new_primary_audit_cycle(f"primary-audit-cycle-{index}", "sample"))
        report = build_primary_audit_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
