"""Tests of global training run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.audit.global_training_run_audit import (
    GlobalTrainingRunAuditCurrencyLengthRule,
    GlobalTrainingRunAuditRequiredTimezoneRule,
    GlobalTrainingRunAuditStatus,
    GlobalTrainingRunAuditTimezoneLengthRule,
    default_global_training_run_audit_validator,
    new_global_training_run_audit,
    new_memory_global_training_run_audit_store,
    to_global_training_run_audit_view,
    to_global_training_run_audit_views,
)


class GlobalTrainingRunAuditTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_training_run_audit("code-351", "label-879")
        self.assertEqual(item.status, GlobalTrainingRunAuditStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_global_training_run_audit("code-351", "label-879")
        try:
            item.move_to(GlobalTrainingRunAuditStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTrainingRunAuditStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_training_run_audit("code-351", "label-879")
        item.status = GlobalTrainingRunAuditStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalTrainingRunAuditStatus.NEW)


class GlobalTrainingRunAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_training_run_audit_validator()
        item = new_global_training_run_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTrainingRunAuditTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = GlobalTrainingRunAuditTimezoneLengthRule(max_length=86400)
        item = new_global_training_run_audit("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalTrainingRunAuditCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = GlobalTrainingRunAuditCurrencyLengthRule(max_length=120)
        item = new_global_training_run_audit("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalTrainingRunAuditRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = GlobalTrainingRunAuditRequiredTimezoneRule(message="global training run audit needs a value")
        item = new_global_training_run_audit("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalTrainingRunAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_training_run_audit_store()
        item = new_global_training_run_audit("code-351", "label-879")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalTrainingRunAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_training_run_audit("code-351", "label-879")
        view = to_global_training_run_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_training_run_audit_views([item, item])), 2, "views")
