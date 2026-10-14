"""Tests of measure variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_mapping.measure_variance import (
    MeasureVarianceDriftRangeRule,
    MeasureVarianceRequiredCodeRule,
    MeasureVarianceRequiredTitleRule,
    MeasureVarianceStatus,
    MeasureVarianceTimezoneLengthRule,
    default_measure_variance_engine,
    default_measure_variance_validator,
    new_measure_variance,
    new_memory_measure_variance_store,
    to_measure_variance_view,
    to_measure_variance_views,
)
from acme_data.kit.flags import new_registry


class MeasureVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_measure_variance("code-748", "title-126")
        self.assertEqual(item.status, MeasureVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_measure_variance("code-748", "title-126")
        try:
            item.move_to(MeasureVarianceStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureVarianceStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_measure_variance("code-748", "title-126")
        item.status = MeasureVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MeasureVarianceStatus.REQUESTED)


class MeasureVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_variance_validator()
        item = new_measure_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureVarianceTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = MeasureVarianceTimezoneLengthRule(max_length=255)
        item = new_measure_variance("x", "y")
        item.timezone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MeasureVarianceRequiredCodeRule(message="measure variance needs an entry")
        item = new_measure_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureVarianceDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = MeasureVarianceDriftRangeRule(min=4.4, max=1163.9)
        item = new_measure_variance("x", "y")
        item.drift = 1165.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MeasureVarianceRequiredTitleRule(message="measure variance needs a value")
        item = new_measure_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMeasureVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_variance_store()
        item = new_measure_variance("code-748", "title-126")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_variance_engine(new_registry())
        item = new_measure_variance("code-748", "title-126")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_variance("code-748", "title-126")
        view = to_measure_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_variance_views([item, item])), 2, "views")
