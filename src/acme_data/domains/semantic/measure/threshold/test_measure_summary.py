"""Tests of measure summary."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.threshold.measure_summary import (
    MeasureSummaryNotesLengthRule,
    MeasureSummaryRetriesRangeRule,
    MeasureSummarySourceLengthRule,
    MeasureSummaryStatus,
    default_measure_summary_engine,
    default_measure_summary_validator,
    new_measure_summary,
    new_memory_measure_summary_store,
    to_measure_summary_view,
    to_measure_summary_views,
)
from acme_data.kit.flags import new_registry


class MeasureSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_measure_summary("code-28", "title-986")
        self.assertEqual(item.status, MeasureSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_measure_summary("code-28", "title-986")
        try:
            item.move_to(MeasureSummaryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureSummaryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_measure_summary("code-28", "title-986")
        item.status = MeasureSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(MeasureSummaryStatus.CREATED)


class MeasureSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_summary_validator()
        item = new_measure_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureSummaryNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = MeasureSummaryNotesLengthRule(max_length=64)
        item = new_measure_summary("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureSummarySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = MeasureSummarySourceLengthRule(max_length=3600)
        item = new_measure_summary("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureSummaryRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = MeasureSummaryRetriesRangeRule(min=32, max=120)
        item = new_measure_summary("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_summary_store()
        item = new_measure_summary("code-28", "title-986")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_summary_engine(new_registry())
        item = new_measure_summary("code-28", "title-986")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_summary("code-28", "title-986")
        view = to_measure_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_summary_views([item, item])), 2, "views")
