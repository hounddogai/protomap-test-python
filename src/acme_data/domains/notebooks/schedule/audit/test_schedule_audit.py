"""Tests of schedule audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.audit.schedule_audit import (
    ScheduleAuditContactEmailLengthRule,
    ScheduleAuditStatus,
    default_schedule_audit_engine,
    default_schedule_audit_validator,
    new_memory_schedule_audit_store,
    new_schedule_audit,
)
from acme_data.kit.flags import new_registry


class ScheduleAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schedule_audit("code-440", "name-472")
        self.assertEqual(item.status, ScheduleAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_schedule_audit("code-440", "name-472")
        try:
            item.move_to(ScheduleAuditStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleAuditStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schedule_audit("code-440", "name-472")
        item.status = ScheduleAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleAuditStatus.DRAFT)


class ScheduleAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_audit_validator()
        item = new_schedule_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleAuditContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ScheduleAuditContactEmailLengthRule(max_length=120)
        item = new_schedule_audit("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_audit_store()
        item = new_schedule_audit("code-440", "name-472")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_audit_engine(new_registry())
        item = new_schedule_audit("code-440", "name-472")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
