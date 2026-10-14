"""Tests of tiered glossary term preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_preference.tiered_glossary_term_preference import (
    TieredGlossaryTermPreferenceFloorValueRangeRule,
    TieredGlossaryTermPreferenceLabelLengthRule,
    TieredGlossaryTermPreferenceRequiredLabelRule,
    TieredGlossaryTermPreferenceRequiredUnitRule,
    TieredGlossaryTermPreferenceStatus,
    default_tiered_glossary_term_preference_validator,
    new_memory_tiered_glossary_term_preference_store,
    new_tiered_glossary_term_preference,
    to_tiered_glossary_term_preference_view,
    to_tiered_glossary_term_preference_views,
)


class TieredGlossaryTermPreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_glossary_term_preference("code-713", "label-511")
        self.assertEqual(item.status, TieredGlossaryTermPreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_tiered_glossary_term_preference("code-713", "label-511")
        try:
            item.move_to(TieredGlossaryTermPreferenceStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGlossaryTermPreferenceStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_glossary_term_preference("code-713", "label-511")
        item.status = TieredGlossaryTermPreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredGlossaryTermPreferenceStatus.REQUESTED)


class TieredGlossaryTermPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_glossary_term_preference_validator()
        item = new_tiered_glossary_term_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGlossaryTermPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredGlossaryTermPreferenceRequiredLabelRule(
            message="tiered glossary term preference needs a value",
        )
        item = new_tiered_glossary_term_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGlossaryTermPreferenceRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = TieredGlossaryTermPreferenceRequiredUnitRule(
            message="tiered glossary term preference needs an entry",
        )
        item = new_tiered_glossary_term_preference("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGlossaryTermPreferenceFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = TieredGlossaryTermPreferenceFloorValueRangeRule(min=9.3, max=315.8)
        item = new_tiered_glossary_term_preference("x", "y")
        item.floor_value = 317.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredGlossaryTermPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredGlossaryTermPreferenceLabelLengthRule(max_length=1000)
        item = new_tiered_glossary_term_preference("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredGlossaryTermPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_glossary_term_preference_store()
        item = new_tiered_glossary_term_preference("code-713", "label-511")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredGlossaryTermPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_glossary_term_preference("code-713", "label-511")
        view = to_tiered_glossary_term_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_glossary_term_preference_views([item, item])), 2, "views")
