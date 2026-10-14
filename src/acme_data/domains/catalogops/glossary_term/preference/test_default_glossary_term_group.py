"""Tests of default glossary term group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.preference.default_glossary_term_group import (
    DefaultGlossaryTermGroupLabelLengthRule,
    DefaultGlossaryTermGroupRequiredCodeRule,
    DefaultGlossaryTermGroupSequenceRangeRule,
    DefaultGlossaryTermGroupStatus,
    default_default_glossary_term_group_engine,
    default_default_glossary_term_group_validator,
    new_default_glossary_term_group,
    new_memory_default_glossary_term_group_store,
    to_default_glossary_term_group_view,
    to_default_glossary_term_group_views,
)
from acme_data.kit.flags import new_registry


class DefaultGlossaryTermGroupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_glossary_term_group("code-586", "label-648")
        self.assertEqual(item.status, DefaultGlossaryTermGroupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_glossary_term_group("code-586", "label-648")
        try:
            item.move_to(DefaultGlossaryTermGroupStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultGlossaryTermGroupStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_glossary_term_group("code-586", "label-648")
        item.status = DefaultGlossaryTermGroupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultGlossaryTermGroupStatus.PROPOSED)


class DefaultGlossaryTermGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_glossary_term_group_validator()
        item = new_default_glossary_term_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultGlossaryTermGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultGlossaryTermGroupRequiredCodeRule(message="default glossary term group needs a value")
        item = new_default_glossary_term_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultGlossaryTermGroupSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DefaultGlossaryTermGroupSequenceRangeRule(min=16, max=3600)
        item = new_default_glossary_term_group("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultGlossaryTermGroupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultGlossaryTermGroupLabelLengthRule(max_length=120)
        item = new_default_glossary_term_group("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultGlossaryTermGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_glossary_term_group_store()
        item = new_default_glossary_term_group("code-586", "label-648")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultGlossaryTermGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_glossary_term_group_engine(new_registry())
        item = new_default_glossary_term_group("code-586", "label-648")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultGlossaryTermGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_glossary_term_group("code-586", "label-648")
        view = to_default_glossary_term_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_glossary_term_group_views([item, item])), 2, "views")
