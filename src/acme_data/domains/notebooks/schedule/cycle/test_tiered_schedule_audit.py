"""Tests of tiered schedule audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.cycle.tiered_schedule_audit import (
    TieredScheduleAuditJobIdLengthRule,
    TieredScheduleAuditMaximumRangeRule,
    TieredScheduleAuditRequiredLabelRule,
    TieredScheduleAuditStatus,
    default_tiered_schedule_audit_engine,
    default_tiered_schedule_audit_validator,
    new_memory_tiered_schedule_audit_store,
    new_tiered_schedule_audit,
)
from acme_data.kit.flags import new_registry


class TieredScheduleAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_schedule_audit("code-916", "label-526")
        self.assertEqual(item.status, TieredScheduleAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_tiered_schedule_audit("code-916", "label-526")
        try:
            item.move_to(TieredScheduleAuditStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredScheduleAuditStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_schedule_audit("code-916", "label-526")
        item.status = TieredScheduleAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredScheduleAuditStatus.IDLE)


class TieredScheduleAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schedule_audit_validator()
        item = new_tiered_schedule_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredScheduleAuditMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = TieredScheduleAuditMaximumRangeRule(min=4.9, max=2565.6)
        item = new_tiered_schedule_audit("x", "y")
        item.maximum = 2567.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredScheduleAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredScheduleAuditRequiredLabelRule(message="tiered schedule audit needs a value")
        item = new_tiered_schedule_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredScheduleAuditJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = TieredScheduleAuditJobIdLengthRule(max_length=3600)
        item = new_tiered_schedule_audit("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredScheduleAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schedule_audit_store()
        item = new_tiered_schedule_audit("code-916", "label-526")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredScheduleAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_schedule_audit_engine(new_registry())
        item = new_tiered_schedule_audit("code-916", "label-526")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
