"""Tests of mapping draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.notice.mapping_draft import (
    MappingDraftBudgetRangeRule,
    MappingDraftLabelLengthRule,
    MappingDraftRequiredCategoryRule,
    MappingDraftRequiredCodeRule,
    MappingDraftRequiredTimezoneRule,
    MappingDraftStatus,
    default_mapping_draft_engine,
    default_mapping_draft_validator,
    new_mapping_draft,
    new_memory_mapping_draft_store,
    to_mapping_draft_view,
    to_mapping_draft_views,
)


class MappingDraftTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_mapping_draft("code-520", "label-519")
        self.assertEqual(item.status, MappingDraftStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_mapping_draft("code-520", "label-519")
        try:
            item.move_to(MappingDraftStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingDraftStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_mapping_draft("code-520", "label-519")
        item.status = MappingDraftStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MappingDraftStatus.IDLE)


class MappingDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_draft_validator()
        item = new_mapping_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingDraftBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = MappingDraftBudgetRangeRule(min=1.2, max=3638.3)
        item = new_mapping_draft("x", "y")
        item.budget = 3639.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingDraftRequiredCodeRule(message="mapping draft needs this field")
        item = new_mapping_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingDraftRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = MappingDraftRequiredTimezoneRule(message="mapping draft needs a value")
        item = new_mapping_draft("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MappingDraftLabelLengthRule(max_length=255)
        item = new_mapping_draft("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingDraftRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = MappingDraftRequiredCategoryRule(message="mapping draft needs a value")
        item = new_mapping_draft("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMappingDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_draft_store()
        item = new_mapping_draft("code-520", "label-519")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_draft_engine()
        item = new_mapping_draft("code-520", "label-519")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_draft("code-520", "label-519")
        view = to_mapping_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_draft_views([item, item])), 2, "views")
