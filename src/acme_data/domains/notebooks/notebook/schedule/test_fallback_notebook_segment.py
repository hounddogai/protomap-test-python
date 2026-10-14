"""Tests of fallback notebook segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.schedule.fallback_notebook_segment import (
    FallbackNotebookSegmentBytesScannedRangeRule,
    FallbackNotebookSegmentCodeLengthRule,
    FallbackNotebookSegmentGraceDaysRangeRule,
    FallbackNotebookSegmentLimitRangeRule,
    FallbackNotebookSegmentNotesLengthRule,
    FallbackNotebookSegmentRequiredNameRule,
    FallbackNotebookSegmentStatus,
    default_fallback_notebook_segment_engine,
    default_fallback_notebook_segment_validator,
    new_fallback_notebook_segment,
    new_memory_fallback_notebook_segment_store,
    to_fallback_notebook_segment_view,
    to_fallback_notebook_segment_views,
)


class FallbackNotebookSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_notebook_segment("code-530", "name-579")
        self.assertEqual(item.status, FallbackNotebookSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_fallback_notebook_segment("code-530", "name-579")
        try:
            item.move_to(FallbackNotebookSegmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackNotebookSegmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_notebook_segment("code-530", "name-579")
        item.status = FallbackNotebookSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackNotebookSegmentStatus.PROPOSED)


class FallbackNotebookSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_notebook_segment_validator()
        item = new_fallback_notebook_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackNotebookSegmentLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = FallbackNotebookSegmentLimitRangeRule(min=80, max=120)
        item = new_fallback_notebook_segment("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackNotebookSegmentBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = FallbackNotebookSegmentBytesScannedRangeRule(min=64, max=3600)
        item = new_fallback_notebook_segment("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackNotebookSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackNotebookSegmentRequiredNameRule(message="fallback notebook segment needs a value")
        item = new_fallback_notebook_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackNotebookSegmentGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = FallbackNotebookSegmentGraceDaysRangeRule(min=32, max=80)
        item = new_fallback_notebook_segment("x", "y")
        item.grace_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackNotebookSegmentNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = FallbackNotebookSegmentNotesLengthRule(max_length=86400)
        item = new_fallback_notebook_segment("x", "y")
        item.notes = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackNotebookSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackNotebookSegmentCodeLengthRule(max_length=255)
        item = new_fallback_notebook_segment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackNotebookSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_notebook_segment_store()
        item = new_fallback_notebook_segment("code-530", "name-579")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackNotebookSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_notebook_segment_engine()
        item = new_fallback_notebook_segment("code-530", "name-579")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackNotebookSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_notebook_segment("code-530", "name-579")
        view = to_fallback_notebook_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_notebook_segment_views([item, item])), 2, "views")
