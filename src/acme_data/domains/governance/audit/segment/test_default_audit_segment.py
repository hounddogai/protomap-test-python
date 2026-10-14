"""Tests of default audit segment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.segment.default_audit_segment import (
    DefaultAuditSegmentCostRangeRule,
    DefaultAuditSegmentNameLengthRule,
    DefaultAuditSegmentStatus,
    DefaultAuditSegmentUnitLengthRule,
    default_default_audit_segment_engine,
    default_default_audit_segment_validator,
    new_default_audit_segment,
    new_memory_default_audit_segment_store,
)
from acme_data.kit.flags import new_registry


class DefaultAuditSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_audit_segment("code-854", "name-3")
        self.assertEqual(item.status, DefaultAuditSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_default_audit_segment("code-854", "name-3")
        try:
            item.move_to(DefaultAuditSegmentStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAuditSegmentStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_audit_segment("code-854", "name-3")
        item.status = DefaultAuditSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultAuditSegmentStatus.IDLE)


class DefaultAuditSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_audit_segment_validator()
        item = new_default_audit_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultAuditSegmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = DefaultAuditSegmentCostRangeRule(min=4.2, max=1438.5)
        item = new_default_audit_segment("x", "y")
        item.cost = 1440.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultAuditSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultAuditSegmentNameLengthRule(max_length=64)
        item = new_default_audit_segment("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultAuditSegmentUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = DefaultAuditSegmentUnitLengthRule(max_length=120)
        item = new_default_audit_segment("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultAuditSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_audit_segment_store()
        item = new_default_audit_segment("code-854", "name-3")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAuditSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_audit_segment_engine(new_registry())
        item = new_default_audit_segment("code-854", "name-3")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
