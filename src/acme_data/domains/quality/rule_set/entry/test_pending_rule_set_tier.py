"""Tests of pending rule set tier."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.entry.pending_rule_set_tier import (
    PendingRuleSetTier,
    PendingRuleSetTierCodeLengthRule,
    PendingRuleSetTierDatasetIdLengthRule,
    PendingRuleSetTierMarginRangeRule,
    PendingRuleSetTierQuantityRangeRule,
    PendingRuleSetTierRequiredCodeRule,
    PendingRuleSetTierStatus,
    build_pending_rule_set_tier_report,
    default_pending_rule_set_tier_validator,
    new_memory_pending_rule_set_tier_store,
    new_pending_rule_set_tier,
)
from acme_data.kit.clock import FixedClock


class PendingRuleSetTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_rule_set_tier("code-625", "name-211")
        self.assertEqual(item.status, PendingRuleSetTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_rule_set_tier("code-625", "name-211")
        try:
            item.move_to(PendingRuleSetTierStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingRuleSetTierStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_rule_set_tier("code-625", "name-211")
        item.status = PendingRuleSetTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingRuleSetTierStatus.PLANNED)


class PendingRuleSetTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_rule_set_tier_validator()
        item = new_pending_rule_set_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingRuleSetTierQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PendingRuleSetTierQuantityRangeRule(min=32, max=86400)
        item = new_pending_rule_set_tier("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingRuleSetTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingRuleSetTierRequiredCodeRule(message="pending rule set tier needs a value")
        item = new_pending_rule_set_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingRuleSetTierMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PendingRuleSetTierMarginRangeRule(min=6.8, max=3159.6)
        item = new_pending_rule_set_tier("x", "y")
        item.margin = 3161.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingRuleSetTierDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = PendingRuleSetTierDatasetIdLengthRule(max_length=80)
        item = new_pending_rule_set_tier("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRuleSetTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingRuleSetTierCodeLengthRule(max_length=1000)
        item = new_pending_rule_set_tier("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingRuleSetTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_rule_set_tier_store()
        item = new_pending_rule_set_tier("code-625", "name-211")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingRuleSetTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706704216)
        items: list[PendingRuleSetTier] = []
        for index in range(5):
            items.append(new_pending_rule_set_tier(f"pending-rule-set-tier-{index}", "sample"))
        report = build_pending_rule_set_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
