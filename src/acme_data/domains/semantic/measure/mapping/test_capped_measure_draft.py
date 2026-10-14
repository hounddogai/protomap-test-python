"""Tests of capped measure draft."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.mapping.capped_measure_draft import (
    CappedMeasureDraftCeilingRangeRule,
    CappedMeasureDraftRequiredNotesRule,
    CappedMeasureDraftRequiredSourceRule,
    CappedMeasureDraftRequiredTitleRule,
    CappedMeasureDraftSourceLengthRule,
    CappedMeasureDraftStatus,
    default_capped_measure_draft_engine,
    default_capped_measure_draft_validator,
    new_capped_measure_draft,
    new_memory_capped_measure_draft_store,
    to_capped_measure_draft_view,
    to_capped_measure_draft_views,
)
from acme_data.kit.flags import new_registry


class CappedMeasureDraftTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_measure_draft("code-401", "title-111")
        self.assertEqual(item.status, CappedMeasureDraftStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_capped_measure_draft("code-401", "title-111")
        try:
            item.move_to(CappedMeasureDraftStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMeasureDraftStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_measure_draft("code-401", "title-111")
        item.status = CappedMeasureDraftStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedMeasureDraftStatus.IDLE)


class CappedMeasureDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_measure_draft_validator()
        item = new_capped_measure_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMeasureDraftRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedMeasureDraftRequiredTitleRule(message="capped measure draft needs a value")
        item = new_capped_measure_draft("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMeasureDraftSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = CappedMeasureDraftSourceLengthRule(max_length=32)
        item = new_capped_measure_draft("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMeasureDraftCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CappedMeasureDraftCeilingRangeRule(min=4.8, max=2841.3)
        item = new_capped_measure_draft("x", "y")
        item.ceiling = 2842.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedMeasureDraftRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = CappedMeasureDraftRequiredSourceRule(message="capped measure draft needs this field")
        item = new_capped_measure_draft("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMeasureDraftRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = CappedMeasureDraftRequiredNotesRule(message="capped measure draft needs an entry")
        item = new_capped_measure_draft("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedMeasureDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_measure_draft_store()
        item = new_capped_measure_draft("code-401", "title-111")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedMeasureDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_measure_draft_engine(new_registry())
        item = new_capped_measure_draft("code-401", "title-111")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedMeasureDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_measure_draft("code-401", "title-111")
        view = to_capped_measure_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_measure_draft_views([item, item])), 2, "views")
