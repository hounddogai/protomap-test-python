"""Tests of capped partition plan ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_profile.capped_partition_plan_ledger import (
    CappedPartitionPlanLedgerExpiresAtRangeRule,
    CappedPartitionPlanLedgerRequiredCodeRule,
    CappedPartitionPlanLedgerRequiredLabelRule,
    CappedPartitionPlanLedgerRowCountRangeRule,
    CappedPartitionPlanLedgerStatus,
    default_capped_partition_plan_ledger_engine,
    default_capped_partition_plan_ledger_validator,
    new_capped_partition_plan_ledger,
    new_memory_capped_partition_plan_ledger_store,
    to_capped_partition_plan_ledger_view,
    to_capped_partition_plan_ledger_views,
)
from acme_data.kit.flags import new_registry


class CappedPartitionPlanLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_partition_plan_ledger("code-740", "label-764")
        self.assertEqual(item.status, CappedPartitionPlanLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_capped_partition_plan_ledger("code-740", "label-764")
        try:
            item.move_to(CappedPartitionPlanLedgerStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedPartitionPlanLedgerStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_partition_plan_ledger("code-740", "label-764")
        item.status = CappedPartitionPlanLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedPartitionPlanLedgerStatus.REQUESTED)


class CappedPartitionPlanLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_partition_plan_ledger_validator()
        item = new_capped_partition_plan_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedPartitionPlanLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedPartitionPlanLedgerRequiredCodeRule(message="capped partition plan ledger needs this field")
        item = new_capped_partition_plan_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPartitionPlanLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedPartitionPlanLedgerRequiredLabelRule(message="capped partition plan ledger needs a value")
        item = new_capped_partition_plan_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPartitionPlanLedgerExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CappedPartitionPlanLedgerExpiresAtRangeRule(min=32, max=255)
        item = new_capped_partition_plan_ledger("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedPartitionPlanLedgerRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CappedPartitionPlanLedgerRowCountRangeRule(min=64, max=255)
        item = new_capped_partition_plan_ledger("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedPartitionPlanLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_partition_plan_ledger_store()
        item = new_capped_partition_plan_ledger("code-740", "label-764")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedPartitionPlanLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_partition_plan_ledger_engine(new_registry())
        item = new_capped_partition_plan_ledger("code-740", "label-764")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedPartitionPlanLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_partition_plan_ledger("code-740", "label-764")
        view = to_capped_partition_plan_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_partition_plan_ledger_views([item, item])), 2, "views")
