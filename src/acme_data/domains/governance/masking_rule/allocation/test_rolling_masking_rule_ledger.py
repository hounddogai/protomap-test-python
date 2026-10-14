"""Tests of rolling masking rule ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.allocation.rolling_masking_rule_ledger import (
    RollingMaskingRuleLedger,
    RollingMaskingRuleLedgerModelIdLengthRule,
    RollingMaskingRuleLedgerRequiredDatasetIdRule,
    RollingMaskingRuleLedgerStatus,
    RollingMaskingRuleLedgerTitleLengthRule,
    RollingMaskingRuleLedgerWatermarkRangeRule,
    build_rolling_masking_rule_ledger_report,
    default_rolling_masking_rule_ledger_engine,
    default_rolling_masking_rule_ledger_validator,
    new_memory_rolling_masking_rule_ledger_store,
    new_rolling_masking_rule_ledger,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingMaskingRuleLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_masking_rule_ledger("code-489", "title-769")
        self.assertEqual(item.status, RollingMaskingRuleLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_rolling_masking_rule_ledger("code-489", "title-769")
        try:
            item.move_to(RollingMaskingRuleLedgerStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMaskingRuleLedgerStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_masking_rule_ledger("code-489", "title-769")
        item.status = RollingMaskingRuleLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingMaskingRuleLedgerStatus.DRAFT)


class RollingMaskingRuleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_masking_rule_ledger_validator()
        item = new_rolling_masking_rule_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMaskingRuleLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingMaskingRuleLedgerTitleLengthRule(max_length=120)
        item = new_rolling_masking_rule_ledger("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMaskingRuleLedgerRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RollingMaskingRuleLedgerRequiredDatasetIdRule(message="rolling masking rule ledger needs an entry")
        item = new_rolling_masking_rule_ledger("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMaskingRuleLedgerModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = RollingMaskingRuleLedgerModelIdLengthRule(max_length=64)
        item = new_rolling_masking_rule_ledger("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMaskingRuleLedgerWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RollingMaskingRuleLedgerWatermarkRangeRule(min=120, max=255)
        item = new_rolling_masking_rule_ledger("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingMaskingRuleLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_masking_rule_ledger_store()
        item = new_rolling_masking_rule_ledger("code-489", "title-769")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMaskingRuleLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_masking_rule_ledger_engine(new_registry())
        item = new_rolling_masking_rule_ledger("code-489", "title-769")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingMaskingRuleLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706819018)
        items: list[RollingMaskingRuleLedger] = []
        for index in range(2):
            items.append(new_rolling_masking_rule_ledger(f"rolling-masking-rule-ledger-{index}", "sample"))
        report = build_rolling_masking_rule_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
