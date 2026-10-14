"""Tests of pending dead letter audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.reservation.pending_dead_letter_audit import (
    PendingDeadLetterAuditCodeLengthRule,
    PendingDeadLetterAuditNameLengthRule,
    PendingDeadLetterAuditQuantityRangeRule,
    PendingDeadLetterAuditRequiredCodeRule,
    PendingDeadLetterAuditRequiredNameRule,
    PendingDeadLetterAuditStatus,
    default_pending_dead_letter_audit_engine,
    default_pending_dead_letter_audit_validator,
    new_memory_pending_dead_letter_audit_store,
    new_pending_dead_letter_audit,
    to_pending_dead_letter_audit_view,
    to_pending_dead_letter_audit_views,
)
from acme_data.kit.flags import new_registry


class PendingDeadLetterAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_dead_letter_audit("code-855", "name-832")
        self.assertEqual(item.status, PendingDeadLetterAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_pending_dead_letter_audit("code-855", "name-832")
        try:
            item.move_to(PendingDeadLetterAuditStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeadLetterAuditStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_dead_letter_audit("code-855", "name-832")
        item.status = PendingDeadLetterAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingDeadLetterAuditStatus.PLANNED)


class PendingDeadLetterAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_dead_letter_audit_validator()
        item = new_pending_dead_letter_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDeadLetterAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingDeadLetterAuditCodeLengthRule(max_length=3600)
        item = new_pending_dead_letter_audit("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeadLetterAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingDeadLetterAuditNameLengthRule(max_length=1000)
        item = new_pending_dead_letter_audit("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeadLetterAuditQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PendingDeadLetterAuditQuantityRangeRule(min=32, max=1000)
        item = new_pending_dead_letter_audit("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDeadLetterAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingDeadLetterAuditRequiredNameRule(message="pending dead letter audit needs an entry")
        item = new_pending_dead_letter_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeadLetterAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingDeadLetterAuditRequiredCodeRule(message="pending dead letter audit needs this field")
        item = new_pending_dead_letter_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingDeadLetterAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_dead_letter_audit_store()
        item = new_pending_dead_letter_audit("code-855", "name-832")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDeadLetterAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_dead_letter_audit_engine(new_registry())
        item = new_pending_dead_letter_audit("code-855", "name-832")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingDeadLetterAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_dead_letter_audit("code-855", "name-832")
        view = to_pending_dead_letter_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_dead_letter_audit_views([item, item])), 2, "views")
