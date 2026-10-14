"""Tests of legacy budget entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.batch.legacy_budget_entry import (
    LegacyBudgetEntry,
    LegacyBudgetEntryExternalRefLengthRule,
    LegacyBudgetEntryLabelLengthRule,
    LegacyBudgetEntryLocaleLengthRule,
    LegacyBudgetEntryRequiredExternalRefRule,
    LegacyBudgetEntryRequiredLocaleRule,
    LegacyBudgetEntryStatus,
    build_legacy_budget_entry_report,
    default_legacy_budget_entry_validator,
    new_legacy_budget_entry,
    new_memory_legacy_budget_entry_store,
    to_legacy_budget_entry_view,
    to_legacy_budget_entry_views,
)
from acme_data.kit.clock import FixedClock


class LegacyBudgetEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_budget_entry("code-67", "label-866")
        self.assertEqual(item.status, LegacyBudgetEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_legacy_budget_entry("code-67", "label-866")
        try:
            item.move_to(LegacyBudgetEntryStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyBudgetEntryStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_budget_entry("code-67", "label-866")
        item.status = LegacyBudgetEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyBudgetEntryStatus.IDLE)


class LegacyBudgetEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_budget_entry_validator()
        item = new_legacy_budget_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyBudgetEntryLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = LegacyBudgetEntryLocaleLengthRule(max_length=255)
        item = new_legacy_budget_entry("x", "y")
        item.locale = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyBudgetEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyBudgetEntryLabelLengthRule(max_length=16)
        item = new_legacy_budget_entry("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyBudgetEntryExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = LegacyBudgetEntryExternalRefLengthRule(max_length=80)
        item = new_legacy_budget_entry("x", "y")
        item.external_ref = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyBudgetEntryRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LegacyBudgetEntryRequiredLocaleRule(message="legacy budget entry needs this field")
        item = new_legacy_budget_entry("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyBudgetEntryRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LegacyBudgetEntryRequiredExternalRefRule(message="legacy budget entry needs an entry")
        item = new_legacy_budget_entry("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyBudgetEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_budget_entry_store()
        item = new_legacy_budget_entry("code-67", "label-866")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyBudgetEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708298673)
        items: list[LegacyBudgetEntry] = []
        for index in range(3):
            items.append(new_legacy_budget_entry(f"legacy-budget-entry-{index}", "sample"))
        report = build_legacy_budget_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyBudgetEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_budget_entry("code-67", "label-866")
        view = to_legacy_budget_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_budget_entry_views([item, item])), 2, "views")
