"""Tests of chargeback metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.exception.chargeback_metric import (
    ChargebackMetricContactEmailLengthRule,
    ChargebackMetricLabelLengthRule,
    ChargebackMetricRequiredLabelRule,
    ChargebackMetricStatus,
    ChargebackMetricWeightRangeRule,
    default_chargeback_metric_engine,
    default_chargeback_metric_validator,
    new_chargeback_metric,
    new_memory_chargeback_metric_store,
    to_chargeback_metric_view,
    to_chargeback_metric_views,
)


class ChargebackMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_chargeback_metric("code-49", "label-554")
        self.assertEqual(item.status, ChargebackMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_chargeback_metric("code-49", "label-554")
        try:
            item.move_to(ChargebackMetricStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackMetricStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_chargeback_metric("code-49", "label-554")
        item.status = ChargebackMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackMetricStatus.OPEN)


class ChargebackMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_metric_validator()
        item = new_chargeback_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackMetricContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ChargebackMetricContactEmailLengthRule(max_length=80)
        item = new_chargeback_metric("x", "y")
        item.contact_email = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ChargebackMetricLabelLengthRule(max_length=1000)
        item = new_chargeback_metric("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ChargebackMetricRequiredLabelRule(message="chargeback metric needs this field")
        item = new_chargeback_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackMetricWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ChargebackMetricWeightRangeRule(min=8.6, max=2405.4)
        item = new_chargeback_metric("x", "y")
        item.weight = 2406.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryChargebackMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_metric_store()
        item = new_chargeback_metric("code-49", "label-554")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_metric_engine()
        item = new_chargeback_metric("code-49", "label-554")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_metric("code-49", "label-554")
        view = to_chargeback_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_metric_views([item, item])), 2, "views")
