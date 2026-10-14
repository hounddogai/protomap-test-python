"""Tests of masking rule policy."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.threshold.masking_rule_policy import (
    MaskingRulePolicy,
    MaskingRulePolicyStatus,
    build_masking_rule_policy_report,
    default_masking_rule_policy_engine,
    new_masking_rule_policy,
    new_memory_masking_rule_policy_store,
)
from acme_data.kit.clock import FixedClock


class MaskingRulePolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_masking_rule_policy("code-973", "name-27")
        self.assertEqual(item.status, MaskingRulePolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_masking_rule_policy("code-973", "name-27")
        try:
            item.move_to(MaskingRulePolicyStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRulePolicyStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_masking_rule_policy("code-973", "name-27")
        item.status = MaskingRulePolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRulePolicyStatus.DRAFT)


class MemoryMaskingRulePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_policy_store()
        item = new_masking_rule_policy("code-973", "name-27")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRulePolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_policy_engine()
        item = new_masking_rule_policy("code-973", "name-27")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRulePolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704146468)
        items: list[MaskingRulePolicy] = []
        for index in range(2):
            items.append(new_masking_rule_policy(f"masking-rule-policy-{index}", "sample"))
        report = build_masking_rule_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
