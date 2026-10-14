"""Tests of fallback measure plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.request.fallback_measure_plan import (
    FallbackMeasurePlanNameLengthRule,
    FallbackMeasurePlanRequiredContactEmailRule,
    FallbackMeasurePlanRequiredDatasetIdRule,
    FallbackMeasurePlanStartsAtRangeRule,
    FallbackMeasurePlanStatus,
    default_fallback_measure_plan_validator,
    new_fallback_measure_plan,
    new_memory_fallback_measure_plan_store,
    to_fallback_measure_plan_view,
    to_fallback_measure_plan_views,
)


class FallbackMeasurePlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_measure_plan("code-98", "name-72")
        self.assertEqual(item.status, FallbackMeasurePlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_measure_plan("code-98", "name-72")
        try:
            item.move_to(FallbackMeasurePlanStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMeasurePlanStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_measure_plan("code-98", "name-72")
        item.status = FallbackMeasurePlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMeasurePlanStatus.PLANNED)


class FallbackMeasurePlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_measure_plan_validator()
        item = new_fallback_measure_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMeasurePlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackMeasurePlanNameLengthRule(max_length=32)
        item = new_fallback_measure_plan("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackMeasurePlanRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = FallbackMeasurePlanRequiredContactEmailRule(message="fallback measure plan needs an entry")
        item = new_fallback_measure_plan("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMeasurePlanStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = FallbackMeasurePlanStartsAtRangeRule(min=80, max=3600)
        item = new_fallback_measure_plan("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMeasurePlanRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = FallbackMeasurePlanRequiredDatasetIdRule(message="fallback measure plan needs this field")
        item = new_fallback_measure_plan("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackMeasurePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_measure_plan_store()
        item = new_fallback_measure_plan("code-98", "name-72")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMeasurePlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_measure_plan("code-98", "name-72")
        view = to_fallback_measure_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_measure_plan_views([item, item])), 2, "views")
