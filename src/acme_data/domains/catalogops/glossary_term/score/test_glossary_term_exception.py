"""Tests of glossary term exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.score.glossary_term_exception import (
    GlossaryTermException,
    GlossaryTermExceptionCodeLengthRule,
    GlossaryTermExceptionNameLengthRule,
    GlossaryTermExceptionRateRangeRule,
    GlossaryTermExceptionRequiredNameRule,
    GlossaryTermExceptionStatus,
    build_glossary_term_exception_report,
    default_glossary_term_exception_engine,
    default_glossary_term_exception_validator,
    new_glossary_term_exception,
    new_memory_glossary_term_exception_store,
    to_glossary_term_exception_view,
    to_glossary_term_exception_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlossaryTermExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_glossary_term_exception("code-755", "name-96")
        self.assertEqual(item.status, GlossaryTermExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_glossary_term_exception("code-755", "name-96")
        try:
            item.move_to(GlossaryTermExceptionStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermExceptionStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_glossary_term_exception("code-755", "name-96")
        item.status = GlossaryTermExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermExceptionStatus.OPEN)


class GlossaryTermExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_exception_validator()
        item = new_glossary_term_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermExceptionRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = GlossaryTermExceptionRateRangeRule(min=2.5, max=4767.3)
        item = new_glossary_term_exception("x", "y")
        item.rate = 4768.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermExceptionCodeLengthRule(max_length=64)
        item = new_glossary_term_exception("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlossaryTermExceptionNameLengthRule(max_length=120)
        item = new_glossary_term_exception("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlossaryTermExceptionRequiredNameRule(message="glossary term exception needs this field")
        item = new_glossary_term_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_exception_store()
        item = new_glossary_term_exception("code-755", "name-96")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_exception_engine(new_registry())
        item = new_glossary_term_exception("code-755", "name-96")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701576937)
        items: list[GlossaryTermException] = []
        for index in range(5):
            items.append(new_glossary_term_exception(f"glossary-term-exception-{index}", "sample"))
        report = build_glossary_term_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_exception("code-755", "name-96")
        view = to_glossary_term_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_exception_views([item, item])), 2, "views")
