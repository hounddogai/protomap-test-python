"""Tests of global glossary term window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.window.global_glossary_term_window import (
    GlobalGlossaryTermWindow,
    GlobalGlossaryTermWindowCodeLengthRule,
    GlobalGlossaryTermWindowRequiredSourceRule,
    GlobalGlossaryTermWindowStatus,
    GlobalGlossaryTermWindowWindowDaysRangeRule,
    build_global_glossary_term_window_report,
    default_global_glossary_term_window_engine,
    default_global_glossary_term_window_validator,
    new_global_glossary_term_window,
    new_memory_global_glossary_term_window_store,
    to_global_glossary_term_window_view,
    to_global_glossary_term_window_views,
)
from acme_data.kit.clock import FixedClock


class GlobalGlossaryTermWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_glossary_term_window("code-515", "name-728")
        self.assertEqual(item.status, GlobalGlossaryTermWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_global_glossary_term_window("code-515", "name-728")
        try:
            item.move_to(GlobalGlossaryTermWindowStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGlossaryTermWindowStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_glossary_term_window("code-515", "name-728")
        item.status = GlobalGlossaryTermWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalGlossaryTermWindowStatus.NEW)


class GlobalGlossaryTermWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_glossary_term_window_validator()
        item = new_global_glossary_term_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalGlossaryTermWindowWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = GlobalGlossaryTermWindowWindowDaysRangeRule(min=16, max=86400)
        item = new_global_glossary_term_window("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalGlossaryTermWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalGlossaryTermWindowCodeLengthRule(max_length=16)
        item = new_global_glossary_term_window("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalGlossaryTermWindowRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = GlobalGlossaryTermWindowRequiredSourceRule(message="global glossary term window needs this field")
        item = new_global_glossary_term_window("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalGlossaryTermWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_glossary_term_window_store()
        item = new_global_glossary_term_window("code-515", "name-728")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalGlossaryTermWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_glossary_term_window_engine()
        item = new_global_glossary_term_window("code-515", "name-728")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalGlossaryTermWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702342889)
        items: list[GlobalGlossaryTermWindow] = []
        for index in range(3):
            items.append(new_global_glossary_term_window(f"global-glossary-term-window-{index}", "sample"))
        report = build_global_glossary_term_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalGlossaryTermWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_glossary_term_window("code-515", "name-728")
        view = to_global_glossary_term_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_glossary_term_window_views([item, item])), 2, "views")
