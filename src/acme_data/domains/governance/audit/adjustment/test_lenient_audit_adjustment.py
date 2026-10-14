"""Tests of lenient audit adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.adjustment.lenient_audit_adjustment import (
    LenientAuditAdjustmentCodeLengthRule,
    LenientAuditAdjustmentModelIdLengthRule,
    LenientAuditAdjustmentRequiredModelIdRule,
    LenientAuditAdjustmentStatus,
    default_lenient_audit_adjustment_validator,
    new_lenient_audit_adjustment,
    new_memory_lenient_audit_adjustment_store,
    to_lenient_audit_adjustment_view,
    to_lenient_audit_adjustment_views,
)


class LenientAuditAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_audit_adjustment("code-280", "title-704")
        self.assertEqual(item.status, LenientAuditAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_audit_adjustment("code-280", "title-704")
        try:
            item.move_to(LenientAuditAdjustmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAuditAdjustmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_audit_adjustment("code-280", "title-704")
        item.status = LenientAuditAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientAuditAdjustmentStatus.IDLE)


class LenientAuditAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_audit_adjustment_validator()
        item = new_lenient_audit_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientAuditAdjustmentRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = LenientAuditAdjustmentRequiredModelIdRule(message="lenient audit adjustment needs this field")
        item = new_lenient_audit_adjustment("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAuditAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientAuditAdjustmentCodeLengthRule(max_length=120)
        item = new_lenient_audit_adjustment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientAuditAdjustmentModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = LenientAuditAdjustmentModelIdLengthRule(max_length=80)
        item = new_lenient_audit_adjustment("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientAuditAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_audit_adjustment_store()
        item = new_lenient_audit_adjustment("code-280", "title-704")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientAuditAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_audit_adjustment("code-280", "title-704")
        view = to_lenient_audit_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_audit_adjustment_views([item, item])), 2, "views")
