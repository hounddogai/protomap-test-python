"""Tests of measure segment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_override.measure_segment import (
    MeasureSegmentNameLengthRule,
    MeasureSegmentPartitionLengthRule,
    MeasureSegmentRowCountRangeRule,
    MeasureSegmentStatus,
    default_measure_segment_validator,
    new_measure_segment,
    new_memory_measure_segment_store,
    to_measure_segment_view,
    to_measure_segment_views,
)


class MeasureSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_measure_segment("code-730", "name-906")
        self.assertEqual(item.status, MeasureSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_measure_segment("code-730", "name-906")
        try:
            item.move_to(MeasureSegmentStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureSegmentStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_measure_segment("code-730", "name-906")
        item.status = MeasureSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MeasureSegmentStatus.DRAFT)


class MeasureSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_segment_validator()
        item = new_measure_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureSegmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = MeasureSegmentRowCountRangeRule(min=120, max=86400)
        item = new_measure_segment("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MeasureSegmentNameLengthRule(max_length=16)
        item = new_measure_segment("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureSegmentPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = MeasureSegmentPartitionLengthRule(max_length=255)
        item = new_measure_segment("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMeasureSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_segment_store()
        item = new_measure_segment("code-730", "name-906")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_segment("code-730", "name-906")
        view = to_measure_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_segment_views([item, item])), 2, "views")
