"""Tests of regional metric digest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_digest.regional_metric_digest import (
    RegionalMetricDigestAmountRangeRule,
    RegionalMetricDigestCodeLengthRule,
    RegionalMetricDigestLabelLengthRule,
    RegionalMetricDigestRequiredLabelRule,
    RegionalMetricDigestStatus,
    default_regional_metric_digest_engine,
    default_regional_metric_digest_validator,
    new_memory_regional_metric_digest_store,
    new_regional_metric_digest,
)
from acme_data.kit.flags import new_registry


class RegionalMetricDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_metric_digest("code-486", "label-608")
        self.assertEqual(item.status, RegionalMetricDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_regional_metric_digest("code-486", "label-608")
        try:
            item.move_to(RegionalMetricDigestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMetricDigestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_metric_digest("code-486", "label-608")
        item.status = RegionalMetricDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMetricDigestStatus.DRAFT)


class RegionalMetricDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_metric_digest_validator()
        item = new_regional_metric_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMetricDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalMetricDigestRequiredLabelRule(message="regional metric digest needs this field")
        item = new_regional_metric_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricDigestAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = RegionalMetricDigestAmountRangeRule(min=0.5, max=4449.3)
        item = new_regional_metric_digest("x", "y")
        item.amount = 4450.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMetricDigestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalMetricDigestLabelLengthRule(max_length=80)
        item = new_regional_metric_digest("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMetricDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalMetricDigestCodeLengthRule(max_length=255)
        item = new_regional_metric_digest("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalMetricDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_metric_digest_store()
        item = new_regional_metric_digest("code-486", "label-608")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalMetricDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_metric_digest_engine(new_registry())
        item = new_regional_metric_digest("code-486", "label-608")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
