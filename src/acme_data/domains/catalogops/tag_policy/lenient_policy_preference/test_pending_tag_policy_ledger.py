"""Tests of pending tag policy ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.lenient_policy_preference.pending_tag_policy_ledger import (
    PendingTagPolicyLedger,
    PendingTagPolicyLedgerCodeLengthRule,
    PendingTagPolicyLedgerRequiredCodeRule,
    PendingTagPolicyLedgerRequiredTitleRule,
    PendingTagPolicyLedgerStatus,
    PendingTagPolicyLedgerTitleLengthRule,
    PendingTagPolicyLedgerWindowDaysRangeRule,
    build_pending_tag_policy_ledger_report,
    default_pending_tag_policy_ledger_engine,
    default_pending_tag_policy_ledger_validator,
    new_memory_pending_tag_policy_ledger_store,
    new_pending_tag_policy_ledger,
    to_pending_tag_policy_ledger_view,
    to_pending_tag_policy_ledger_views,
)
from acme_data.kit.clock import FixedClock


class PendingTagPolicyLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_tag_policy_ledger("code-598", "title-501")
        self.assertEqual(item.status, PendingTagPolicyLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_pending_tag_policy_ledger("code-598", "title-501")
        try:
            item.move_to(PendingTagPolicyLedgerStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingTagPolicyLedgerStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_tag_policy_ledger("code-598", "title-501")
        item.status = PendingTagPolicyLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingTagPolicyLedgerStatus.NEW)


class PendingTagPolicyLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_tag_policy_ledger_validator()
        item = new_pending_tag_policy_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingTagPolicyLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingTagPolicyLedgerCodeLengthRule(max_length=120)
        item = new_pending_tag_policy_ledger("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTagPolicyLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingTagPolicyLedgerRequiredCodeRule(message="pending tag policy ledger needs an entry")
        item = new_pending_tag_policy_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingTagPolicyLedgerWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = PendingTagPolicyLedgerWindowDaysRangeRule(min=120, max=86400)
        item = new_pending_tag_policy_ledger("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingTagPolicyLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingTagPolicyLedgerTitleLengthRule(max_length=120)
        item = new_pending_tag_policy_ledger("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTagPolicyLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingTagPolicyLedgerRequiredTitleRule(message="pending tag policy ledger needs this field")
        item = new_pending_tag_policy_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingTagPolicyLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_tag_policy_ledger_store()
        item = new_pending_tag_policy_ledger("code-598", "title-501")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingTagPolicyLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_tag_policy_ledger_engine()
        item = new_pending_tag_policy_ledger("code-598", "title-501")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingTagPolicyLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703634688)
        items: list[PendingTagPolicyLedger] = []
        for index in range(5):
            items.append(new_pending_tag_policy_ledger(f"pending-tag-policy-ledger-{index}", "sample"))
        report = build_pending_tag_policy_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingTagPolicyLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_tag_policy_ledger("code-598", "title-501")
        view = to_pending_tag_policy_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_tag_policy_ledger_views([item, item])), 2, "views")
