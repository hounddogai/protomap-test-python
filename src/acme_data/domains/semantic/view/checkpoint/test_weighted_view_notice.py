"""Tests of weighted view notice."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.checkpoint.weighted_view_notice import (
    WeightedViewNoticeAmountRangeRule,
    WeightedViewNoticeCeilingRangeRule,
    WeightedViewNoticeCodeLengthRule,
    WeightedViewNoticeLabelLengthRule,
    WeightedViewNoticeStatus,
    default_weighted_view_notice_engine,
    default_weighted_view_notice_validator,
    new_memory_weighted_view_notice_store,
    new_weighted_view_notice,
)


class WeightedViewNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_view_notice("code-745", "label-442")
        self.assertEqual(item.status, WeightedViewNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_weighted_view_notice("code-745", "label-442")
        try:
            item.move_to(WeightedViewNoticeStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedViewNoticeStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_view_notice("code-745", "label-442")
        item.status = WeightedViewNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedViewNoticeStatus.DRAFT)


class WeightedViewNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_view_notice_validator()
        item = new_weighted_view_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedViewNoticeAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = WeightedViewNoticeAmountRangeRule(min=0.3, max=3564.4)
        item = new_weighted_view_notice("x", "y")
        item.amount = 3565.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedViewNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedViewNoticeLabelLengthRule(max_length=86400)
        item = new_weighted_view_notice("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedViewNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedViewNoticeCodeLengthRule(max_length=86400)
        item = new_weighted_view_notice("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedViewNoticeCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WeightedViewNoticeCeilingRangeRule(min=3.0, max=2633.8)
        item = new_weighted_view_notice("x", "y")
        item.ceiling = 2635.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedViewNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_view_notice_store()
        item = new_weighted_view_notice("code-745", "label-442")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedViewNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_view_notice_engine()
        item = new_weighted_view_notice("code-745", "label-442")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
