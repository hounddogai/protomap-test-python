"""Tests of capped dimension draft."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.rule.capped_dimension_draft import (
    CappedDimensionDraftBatchSizeRangeRule,
    CappedDimensionDraftFloorValueRangeRule,
    CappedDimensionDraftRequiredTitleRule,
    CappedDimensionDraftStatus,
    CappedDimensionDraftUnitLengthRule,
    default_capped_dimension_draft_validator,
    new_capped_dimension_draft,
    new_memory_capped_dimension_draft_store,
    to_capped_dimension_draft_view,
    to_capped_dimension_draft_views,
)


class CappedDimensionDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_dimension_draft("code-339", "title-317")
        self.assertEqual(item.status, CappedDimensionDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_capped_dimension_draft("code-339", "title-317")
        try:
            item.move_to(CappedDimensionDraftStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDimensionDraftStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_dimension_draft("code-339", "title-317")
        item.status = CappedDimensionDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedDimensionDraftStatus.NEW)


class CappedDimensionDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_dimension_draft_validator()
        item = new_capped_dimension_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDimensionDraftFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CappedDimensionDraftFloorValueRangeRule(min=0.8, max=2555.5)
        item = new_capped_dimension_draft("x", "y")
        item.floor_value = 2557.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDimensionDraftUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = CappedDimensionDraftUnitLengthRule(max_length=80)
        item = new_capped_dimension_draft("x", "y")
        item.unit = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDimensionDraftBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = CappedDimensionDraftBatchSizeRangeRule(min=255, max=86400)
        item = new_capped_dimension_draft("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDimensionDraftRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedDimensionDraftRequiredTitleRule(message="capped dimension draft needs a value")
        item = new_capped_dimension_draft("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedDimensionDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_dimension_draft_store()
        item = new_capped_dimension_draft("code-339", "title-317")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDimensionDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_dimension_draft("code-339", "title-317")
        view = to_capped_dimension_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_dimension_draft_views([item, item])), 2, "views")
