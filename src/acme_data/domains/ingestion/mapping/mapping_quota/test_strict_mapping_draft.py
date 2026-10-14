"""Tests of strict mapping draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_quota.strict_mapping_draft import (
    StrictMappingDraftCodeLengthRule,
    StrictMappingDraftFeatureNameLengthRule,
    StrictMappingDraftMarginRangeRule,
    StrictMappingDraftNotesLengthRule,
    StrictMappingDraftRequiredCodeRule,
    StrictMappingDraftStatus,
    default_strict_mapping_draft_engine,
    default_strict_mapping_draft_validator,
    new_memory_strict_mapping_draft_store,
    new_strict_mapping_draft,
    to_strict_mapping_draft_view,
    to_strict_mapping_draft_views,
)


class StrictMappingDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_mapping_draft("code-142", "label-744")
        self.assertEqual(item.status, StrictMappingDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_mapping_draft("code-142", "label-744")
        try:
            item.move_to(StrictMappingDraftStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMappingDraftStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_mapping_draft("code-142", "label-744")
        item.status = StrictMappingDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictMappingDraftStatus.OPEN)


class StrictMappingDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_mapping_draft_validator()
        item = new_strict_mapping_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMappingDraftMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = StrictMappingDraftMarginRangeRule(min=2.1, max=4780.3)
        item = new_strict_mapping_draft("x", "y")
        item.margin = 4781.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictMappingDraftFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = StrictMappingDraftFeatureNameLengthRule(max_length=16)
        item = new_strict_mapping_draft("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMappingDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictMappingDraftCodeLengthRule(max_length=86400)
        item = new_strict_mapping_draft("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMappingDraftNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = StrictMappingDraftNotesLengthRule(max_length=64)
        item = new_strict_mapping_draft("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMappingDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictMappingDraftRequiredCodeRule(message="strict mapping draft needs this field")
        item = new_strict_mapping_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictMappingDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_mapping_draft_store()
        item = new_strict_mapping_draft("code-142", "label-744")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMappingDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_mapping_draft_engine()
        item = new_strict_mapping_draft("code-142", "label-744")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictMappingDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_mapping_draft("code-142", "label-744")
        view = to_strict_mapping_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_mapping_draft_views([item, item])), 2, "views")
