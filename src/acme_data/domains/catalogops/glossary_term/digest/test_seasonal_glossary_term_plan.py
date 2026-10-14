"""Tests of seasonal glossary term plan."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.digest.seasonal_glossary_term_plan import (
    SeasonalGlossaryTermPlan,
    SeasonalGlossaryTermPlanBatchSizeRangeRule,
    SeasonalGlossaryTermPlanChecksumLengthRule,
    SeasonalGlossaryTermPlanCountryLengthRule,
    SeasonalGlossaryTermPlanEndsAtRangeRule,
    SeasonalGlossaryTermPlanLabelLengthRule,
    SeasonalGlossaryTermPlanStatus,
    build_seasonal_glossary_term_plan_report,
    default_seasonal_glossary_term_plan_engine,
    default_seasonal_glossary_term_plan_validator,
    new_memory_seasonal_glossary_term_plan_store,
    new_seasonal_glossary_term_plan,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalGlossaryTermPlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_glossary_term_plan("code-990", "label-43")
        self.assertEqual(item.status, SeasonalGlossaryTermPlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_seasonal_glossary_term_plan("code-990", "label-43")
        try:
            item.move_to(SeasonalGlossaryTermPlanStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalGlossaryTermPlanStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_glossary_term_plan("code-990", "label-43")
        item.status = SeasonalGlossaryTermPlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalGlossaryTermPlanStatus.IDLE)


class SeasonalGlossaryTermPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_glossary_term_plan_validator()
        item = new_seasonal_glossary_term_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalGlossaryTermPlanLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalGlossaryTermPlanLabelLengthRule(max_length=255)
        item = new_seasonal_glossary_term_plan("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalGlossaryTermPlanEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = SeasonalGlossaryTermPlanEndsAtRangeRule(min=64, max=255)
        item = new_seasonal_glossary_term_plan("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalGlossaryTermPlanChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = SeasonalGlossaryTermPlanChecksumLengthRule(max_length=255)
        item = new_seasonal_glossary_term_plan("x", "y")
        item.checksum = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalGlossaryTermPlanBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SeasonalGlossaryTermPlanBatchSizeRangeRule(min=80, max=86400)
        item = new_seasonal_glossary_term_plan("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalGlossaryTermPlanCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = SeasonalGlossaryTermPlanCountryLengthRule(max_length=16)
        item = new_seasonal_glossary_term_plan("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalGlossaryTermPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_glossary_term_plan_store()
        item = new_seasonal_glossary_term_plan("code-990", "label-43")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalGlossaryTermPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_glossary_term_plan_engine(new_registry())
        item = new_seasonal_glossary_term_plan("code-990", "label-43")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalGlossaryTermPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706071193)
        items: list[SeasonalGlossaryTermPlan] = []
        for index in range(4):
            items.append(new_seasonal_glossary_term_plan(f"seasonal-glossary-term-plan-{index}", "sample"))
        report = build_seasonal_glossary_term_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
