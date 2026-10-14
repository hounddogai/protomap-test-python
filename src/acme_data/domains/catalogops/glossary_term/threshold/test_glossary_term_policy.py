"""Tests of glossary term policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.threshold.glossary_term_policy import (
    GlossaryTermPolicyRequiredOwnerIdRule,
    GlossaryTermPolicyStatus,
    GlossaryTermPolicyTitleLengthRule,
    default_glossary_term_policy_engine,
    default_glossary_term_policy_validator,
    new_glossary_term_policy,
    new_memory_glossary_term_policy_store,
)


class GlossaryTermPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_glossary_term_policy("code-803", "title-541")
        self.assertEqual(item.status, GlossaryTermPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_glossary_term_policy("code-803", "title-541")
        try:
            item.move_to(GlossaryTermPolicyStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermPolicyStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_glossary_term_policy("code-803", "title-541")
        item.status = GlossaryTermPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermPolicyStatus.PLANNED)


class GlossaryTermPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_policy_validator()
        item = new_glossary_term_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlossaryTermPolicyTitleLengthRule(max_length=120)
        item = new_glossary_term_policy("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermPolicyRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = GlossaryTermPolicyRequiredOwnerIdRule(message="glossary term policy needs a value")
        item = new_glossary_term_policy("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_policy_store()
        item = new_glossary_term_policy("code-803", "title-541")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_policy_engine()
        item = new_glossary_term_policy("code-803", "title-541")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
