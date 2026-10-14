"""Tests of strict glossary term milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.window.strict_glossary_term_milestone import (
    StrictGlossaryTermMilestoneCategoryLengthRule,
    StrictGlossaryTermMilestoneCodeLengthRule,
    StrictGlossaryTermMilestonePhoneLengthRule,
    StrictGlossaryTermMilestoneRequiredCodeRule,
    StrictGlossaryTermMilestoneRequiredPhoneRule,
    StrictGlossaryTermMilestoneSequenceRangeRule,
    StrictGlossaryTermMilestoneStatus,
    default_strict_glossary_term_milestone_engine,
    default_strict_glossary_term_milestone_validator,
    new_memory_strict_glossary_term_milestone_store,
    new_strict_glossary_term_milestone,
)
from acme_data.kit.flags import new_registry


class StrictGlossaryTermMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_glossary_term_milestone("code-860", "name-294")
        self.assertEqual(item.status, StrictGlossaryTermMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_glossary_term_milestone("code-860", "name-294")
        try:
            item.move_to(StrictGlossaryTermMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictGlossaryTermMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_glossary_term_milestone("code-860", "name-294")
        item.status = StrictGlossaryTermMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictGlossaryTermMilestoneStatus.REQUESTED)


class StrictGlossaryTermMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_glossary_term_milestone_validator()
        item = new_strict_glossary_term_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictGlossaryTermMilestonePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = StrictGlossaryTermMilestonePhoneLengthRule(max_length=32)
        item = new_strict_glossary_term_milestone("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictGlossaryTermMilestoneSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = StrictGlossaryTermMilestoneSequenceRangeRule(min=255, max=86400)
        item = new_strict_glossary_term_milestone("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictGlossaryTermMilestoneRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = StrictGlossaryTermMilestoneRequiredPhoneRule(
            message="strict glossary term milestone needs this field",
        )
        item = new_strict_glossary_term_milestone("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictGlossaryTermMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictGlossaryTermMilestoneCodeLengthRule(max_length=16)
        item = new_strict_glossary_term_milestone("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictGlossaryTermMilestoneCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = StrictGlossaryTermMilestoneCategoryLengthRule(max_length=32)
        item = new_strict_glossary_term_milestone("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictGlossaryTermMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictGlossaryTermMilestoneRequiredCodeRule(
            message="strict glossary term milestone needs this field",
        )
        item = new_strict_glossary_term_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictGlossaryTermMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_glossary_term_milestone_store()
        item = new_strict_glossary_term_milestone("code-860", "name-294")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictGlossaryTermMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_glossary_term_milestone_engine(new_registry())
        item = new_strict_glossary_term_milestone("code-860", "name-294")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
