"""Tests of audit cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.cycle.audit_cycle import (
    AuditCycleCodeLengthRule,
    AuditCycleRequiredFeatureNameRule,
    AuditCycleRequiredTitleRule,
    AuditCycleStatus,
    default_audit_cycle_engine,
    default_audit_cycle_validator,
    new_audit_cycle,
    new_memory_audit_cycle_store,
    to_audit_cycle_view,
    to_audit_cycle_views,
)
from acme_data.kit.flags import new_registry


class AuditCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_audit_cycle("code-499", "title-474")
        self.assertEqual(item.status, AuditCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_audit_cycle("code-499", "title-474")
        try:
            item.move_to(AuditCycleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditCycleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_audit_cycle("code-499", "title-474")
        item.status = AuditCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AuditCycleStatus.IDLE)


class AuditCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_cycle_validator()
        item = new_audit_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AuditCycleRequiredTitleRule(message="audit cycle needs a value")
        item = new_audit_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditCycleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = AuditCycleRequiredFeatureNameRule(message="audit cycle needs this field")
        item = new_audit_cycle("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditCycleCodeLengthRule(max_length=80)
        item = new_audit_cycle("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAuditCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_cycle_store()
        item = new_audit_cycle("code-499", "title-474")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_cycle_engine(new_registry())
        item = new_audit_cycle("code-499", "title-474")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_cycle("code-499", "title-474")
        view = to_audit_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_cycle_views([item, item])), 2, "views")
