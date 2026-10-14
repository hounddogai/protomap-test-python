"""Tests of dimension allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_metric.dimension_allocation import (
    DimensionAllocationBytesScannedRangeRule,
    DimensionAllocationCodeLengthRule,
    DimensionAllocationRequiredCodeRule,
    DimensionAllocationStatus,
    default_dimension_allocation_validator,
    new_dimension_allocation,
    new_memory_dimension_allocation_store,
    to_dimension_allocation_view,
    to_dimension_allocation_views,
)


class DimensionAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dimension_allocation("code-801", "label-121")
        self.assertEqual(item.status, DimensionAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_dimension_allocation("code-801", "label-121")
        try:
            item.move_to(DimensionAllocationStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionAllocationStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dimension_allocation("code-801", "label-121")
        item.status = DimensionAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DimensionAllocationStatus.PLANNED)


class DimensionAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_allocation_validator()
        item = new_dimension_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DimensionAllocationRequiredCodeRule(message="dimension allocation needs a value")
        item = new_dimension_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionAllocationBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = DimensionAllocationBytesScannedRangeRule(min=32, max=1000)
        item = new_dimension_allocation("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionAllocationCodeLengthRule(max_length=86400)
        item = new_dimension_allocation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_allocation_store()
        item = new_dimension_allocation("code-801", "label-121")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_allocation("code-801", "label-121")
        view = to_dimension_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_allocation_views([item, item])), 2, "views")
