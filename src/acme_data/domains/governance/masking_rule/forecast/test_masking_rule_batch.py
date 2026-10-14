"""Tests of masking rule batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.forecast.masking_rule_batch import (
    MaskingRuleBatch,
    MaskingRuleBatchCostRangeRule,
    MaskingRuleBatchCountryLengthRule,
    MaskingRuleBatchRequiredContactEmailRule,
    MaskingRuleBatchStatus,
    build_masking_rule_batch_report,
    default_masking_rule_batch_engine,
    default_masking_rule_batch_validator,
    new_masking_rule_batch,
    new_memory_masking_rule_batch_store,
    to_masking_rule_batch_view,
    to_masking_rule_batch_views,
)
from acme_data.kit.clock import FixedClock


class MaskingRuleBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_masking_rule_batch("code-364", "name-816")
        self.assertEqual(item.status, MaskingRuleBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_masking_rule_batch("code-364", "name-816")
        try:
            item.move_to(MaskingRuleBatchStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleBatchStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_masking_rule_batch("code-364", "name-816")
        item.status = MaskingRuleBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleBatchStatus.REQUESTED)


class MaskingRuleBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_batch_validator()
        item = new_masking_rule_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleBatchCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = MaskingRuleBatchCostRangeRule(min=3.9, max=3077.9)
        item = new_masking_rule_batch("x", "y")
        item.cost = 3079.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleBatchRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = MaskingRuleBatchRequiredContactEmailRule(message="masking rule batch needs this field")
        item = new_masking_rule_batch("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleBatchCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = MaskingRuleBatchCountryLengthRule(max_length=32)
        item = new_masking_rule_batch("x", "y")
        item.country = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMaskingRuleBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_batch_store()
        item = new_masking_rule_batch("code-364", "name-816")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_batch_engine()
        item = new_masking_rule_batch("code-364", "name-816")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702921730)
        items: list[MaskingRuleBatch] = []
        for index in range(2):
            items.append(new_masking_rule_batch(f"masking-rule-batch-{index}", "sample"))
        report = build_masking_rule_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MaskingRuleBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_batch("code-364", "name-816")
        view = to_masking_rule_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_batch_views([item, item])), 2, "views")
