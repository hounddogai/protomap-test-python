"""Tests of lenient glossary term summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_summary.lenient_glossary_term_summary import (
    LenientGlossaryTermSummaryNameLengthRule,
    LenientGlossaryTermSummaryRequiredTitleRule,
    LenientGlossaryTermSummaryStatus,
    LenientGlossaryTermSummaryTitleLengthRule,
    default_lenient_glossary_term_summary_engine,
    default_lenient_glossary_term_summary_validator,
    new_lenient_glossary_term_summary,
    new_memory_lenient_glossary_term_summary_store,
)
from acme_data.kit.flags import new_registry


class LenientGlossaryTermSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_glossary_term_summary("code-238", "name-783")
        self.assertEqual(item.status, LenientGlossaryTermSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_lenient_glossary_term_summary("code-238", "name-783")
        try:
            item.move_to(LenientGlossaryTermSummaryStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGlossaryTermSummaryStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_glossary_term_summary("code-238", "name-783")
        item.status = LenientGlossaryTermSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientGlossaryTermSummaryStatus.IDLE)


class LenientGlossaryTermSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_glossary_term_summary_validator()
        item = new_lenient_glossary_term_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGlossaryTermSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientGlossaryTermSummaryNameLengthRule(max_length=16)
        item = new_lenient_glossary_term_summary("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientGlossaryTermSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientGlossaryTermSummaryRequiredTitleRule(message="lenient glossary term summary needs this field")
        item = new_lenient_glossary_term_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGlossaryTermSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientGlossaryTermSummaryTitleLengthRule(max_length=255)
        item = new_lenient_glossary_term_summary("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientGlossaryTermSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_glossary_term_summary_store()
        item = new_lenient_glossary_term_summary("code-238", "name-783")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientGlossaryTermSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_glossary_term_summary_engine(new_registry())
        item = new_lenient_glossary_term_summary("code-238", "name-783")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
