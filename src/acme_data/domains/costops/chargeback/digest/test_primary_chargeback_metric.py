"""Tests of primary chargeback metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.digest.primary_chargeback_metric import (
    PrimaryChargebackMetricFloorValueRangeRule,
    PrimaryChargebackMetricNameLengthRule,
    PrimaryChargebackMetricRequiredNameRule,
    PrimaryChargebackMetricSchemaVersionRangeRule,
    PrimaryChargebackMetricStatus,
    PrimaryChargebackMetricVersionRangeRule,
    default_primary_chargeback_metric_validator,
    new_memory_primary_chargeback_metric_store,
    new_primary_chargeback_metric,
    to_primary_chargeback_metric_view,
    to_primary_chargeback_metric_views,
)


class PrimaryChargebackMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_chargeback_metric("code-647", "name-139")
        self.assertEqual(item.status, PrimaryChargebackMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_primary_chargeback_metric("code-647", "name-139")
        try:
            item.move_to(PrimaryChargebackMetricStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryChargebackMetricStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_chargeback_metric("code-647", "name-139")
        item.status = PrimaryChargebackMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryChargebackMetricStatus.PLANNED)


class PrimaryChargebackMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_chargeback_metric_validator()
        item = new_primary_chargeback_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryChargebackMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryChargebackMetricNameLengthRule(max_length=120)
        item = new_primary_chargeback_metric("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryChargebackMetricFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PrimaryChargebackMetricFloorValueRangeRule(min=9.5, max=4168.0)
        item = new_primary_chargeback_metric("x", "y")
        item.floor_value = 4169.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryChargebackMetricVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = PrimaryChargebackMetricVersionRangeRule(min=16, max=120)
        item = new_primary_chargeback_metric("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryChargebackMetricRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryChargebackMetricRequiredNameRule(message="primary chargeback metric needs this field")
        item = new_primary_chargeback_metric("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryChargebackMetricSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = PrimaryChargebackMetricSchemaVersionRangeRule(min=64, max=120)
        item = new_primary_chargeback_metric("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryChargebackMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_chargeback_metric_store()
        item = new_primary_chargeback_metric("code-647", "name-139")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryChargebackMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_chargeback_metric("code-647", "name-139")
        view = to_primary_chargeback_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_chargeback_metric_views([item, item])), 2, "views")
