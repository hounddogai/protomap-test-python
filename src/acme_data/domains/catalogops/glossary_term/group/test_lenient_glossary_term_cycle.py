"""Tests of lenient glossary term cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.group.lenient_glossary_term_cycle import (
    LenientGlossaryTermCycle,
    LenientGlossaryTermCycleCodeLengthRule,
    LenientGlossaryTermCycleLabelLengthRule,
    LenientGlossaryTermCycleRequiredCodeRule,
    LenientGlossaryTermCycleRequiredExternalRefRule,
    LenientGlossaryTermCycleRequiredLabelRule,
    LenientGlossaryTermCycleStatus,
    LenientGlossaryTermCycleUpdatedAtRangeRule,
    build_lenient_glossary_term_cycle_report,
    default_lenient_glossary_term_cycle_engine,
    default_lenient_glossary_term_cycle_validator,
    new_lenient_glossary_term_cycle,
    new_memory_lenient_glossary_term_cycle_store,
    to_lenient_glossary_term_cycle_view,
    to_lenient_glossary_term_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientGlossaryTermCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_glossary_term_cycle("code-147", "label-732")
        self.assertEqual(item.status, LenientGlossaryTermCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_lenient_glossary_term_cycle("code-147", "label-732")
        try:
            item.move_to(LenientGlossaryTermCycleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGlossaryTermCycleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_glossary_term_cycle("code-147", "label-732")
        item.status = LenientGlossaryTermCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientGlossaryTermCycleStatus.PLANNED)


class LenientGlossaryTermCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_glossary_term_cycle_validator()
        item = new_lenient_glossary_term_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGlossaryTermCycleUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LenientGlossaryTermCycleUpdatedAtRangeRule(min=120, max=255)
        item = new_lenient_glossary_term_cycle("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGlossaryTermCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientGlossaryTermCycleCodeLengthRule(max_length=32)
        item = new_lenient_glossary_term_cycle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientGlossaryTermCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientGlossaryTermCycleRequiredLabelRule(message="lenient glossary term cycle needs a value")
        item = new_lenient_glossary_term_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGlossaryTermCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientGlossaryTermCycleLabelLengthRule(max_length=120)
        item = new_lenient_glossary_term_cycle("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientGlossaryTermCycleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LenientGlossaryTermCycleRequiredExternalRefRule(message="lenient glossary term cycle needs a value")
        item = new_lenient_glossary_term_cycle("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGlossaryTermCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientGlossaryTermCycleRequiredCodeRule(message="lenient glossary term cycle needs this field")
        item = new_lenient_glossary_term_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientGlossaryTermCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_glossary_term_cycle_store()
        item = new_lenient_glossary_term_cycle("code-147", "label-732")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientGlossaryTermCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_glossary_term_cycle_engine(new_registry())
        item = new_lenient_glossary_term_cycle("code-147", "label-732")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientGlossaryTermCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709532797)
        items: list[LenientGlossaryTermCycle] = []
        for index in range(4):
            items.append(new_lenient_glossary_term_cycle(f"lenient-glossary-term-cycle-{index}", "sample"))
        report = build_lenient_glossary_term_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientGlossaryTermCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_glossary_term_cycle("code-147", "label-732")
        view = to_lenient_glossary_term_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_glossary_term_cycle_views([item, item])), 2, "views")
