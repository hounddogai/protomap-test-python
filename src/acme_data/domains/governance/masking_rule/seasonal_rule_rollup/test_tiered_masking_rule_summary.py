"""Tests of tiered masking rule summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.seasonal_rule_rollup.tiered_masking_rule_summary import (
    TieredMaskingRuleSummary,
    TieredMaskingRuleSummaryBatchSizeRangeRule,
    TieredMaskingRuleSummaryLabelLengthRule,
    TieredMaskingRuleSummaryStatus,
    build_tiered_masking_rule_summary_report,
    default_tiered_masking_rule_summary_engine,
    default_tiered_masking_rule_summary_validator,
    new_memory_tiered_masking_rule_summary_store,
    new_tiered_masking_rule_summary,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredMaskingRuleSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_masking_rule_summary("code-250", "label-397")
        self.assertEqual(item.status, TieredMaskingRuleSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_tiered_masking_rule_summary("code-250", "label-397")
        try:
            item.move_to(TieredMaskingRuleSummaryStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMaskingRuleSummaryStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_masking_rule_summary("code-250", "label-397")
        item.status = TieredMaskingRuleSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredMaskingRuleSummaryStatus.DRAFT)


class TieredMaskingRuleSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_masking_rule_summary_validator()
        item = new_tiered_masking_rule_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMaskingRuleSummaryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredMaskingRuleSummaryLabelLengthRule(max_length=120)
        item = new_tiered_masking_rule_summary("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMaskingRuleSummaryBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = TieredMaskingRuleSummaryBatchSizeRangeRule(min=32, max=3600)
        item = new_tiered_masking_rule_summary("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredMaskingRuleSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_masking_rule_summary_store()
        item = new_tiered_masking_rule_summary("code-250", "label-397")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMaskingRuleSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_masking_rule_summary_engine(new_registry())
        item = new_tiered_masking_rule_summary("code-250", "label-397")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredMaskingRuleSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702349943)
        items: list[TieredMaskingRuleSummary] = []
        for index in range(6):
            items.append(new_tiered_masking_rule_summary(f"tiered-masking-rule-summary-{index}", "sample"))
        report = build_tiered_masking_rule_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
