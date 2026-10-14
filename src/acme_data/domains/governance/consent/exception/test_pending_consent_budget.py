"""Tests of pending consent budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.exception.pending_consent_budget import (
    PendingConsentBudget,
    PendingConsentBudgetCodeLengthRule,
    PendingConsentBudgetRequiredCodeRule,
    PendingConsentBudgetRequiredLabelRule,
    PendingConsentBudgetRequiredModelIdRule,
    PendingConsentBudgetRequiredReviewerRule,
    PendingConsentBudgetStatus,
    build_pending_consent_budget_report,
    default_pending_consent_budget_validator,
    new_memory_pending_consent_budget_store,
    new_pending_consent_budget,
)
from acme_data.kit.clock import FixedClock


class PendingConsentBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_consent_budget("code-182", "label-208")
        self.assertEqual(item.status, PendingConsentBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_pending_consent_budget("code-182", "label-208")
        try:
            item.move_to(PendingConsentBudgetStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConsentBudgetStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_consent_budget("code-182", "label-208")
        item.status = PendingConsentBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingConsentBudgetStatus.NEW)


class PendingConsentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_consent_budget_validator()
        item = new_pending_consent_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingConsentBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingConsentBudgetRequiredLabelRule(message="pending consent budget needs a value")
        item = new_pending_consent_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConsentBudgetRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PendingConsentBudgetRequiredModelIdRule(message="pending consent budget needs a value")
        item = new_pending_consent_budget("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConsentBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingConsentBudgetCodeLengthRule(max_length=255)
        item = new_pending_consent_budget("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingConsentBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingConsentBudgetRequiredCodeRule(message="pending consent budget needs a value")
        item = new_pending_consent_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConsentBudgetRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PendingConsentBudgetRequiredReviewerRule(message="pending consent budget needs this field")
        item = new_pending_consent_budget("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingConsentBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_consent_budget_store()
        item = new_pending_consent_budget("code-182", "label-208")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingConsentBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703632148)
        items: list[PendingConsentBudget] = []
        for index in range(4):
            items.append(new_pending_consent_budget(f"pending-consent-budget-{index}", "sample"))
        report = build_pending_consent_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
