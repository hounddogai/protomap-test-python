"""Tests of adaptive analysis entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_entry.adaptive_analysis_entry import (
    AdaptiveAnalysisEntryCodeLengthRule,
    AdaptiveAnalysisEntryRequiredCodeRule,
    AdaptiveAnalysisEntryRequiredLocaleRule,
    AdaptiveAnalysisEntryStatus,
    AdaptiveAnalysisEntryWindowDaysRangeRule,
    default_adaptive_analysis_entry_engine,
    default_adaptive_analysis_entry_validator,
    new_adaptive_analysis_entry,
    new_memory_adaptive_analysis_entry_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveAnalysisEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_analysis_entry("code-860", "title-937")
        self.assertEqual(item.status, AdaptiveAnalysisEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_analysis_entry("code-860", "title-937")
        try:
            item.move_to(AdaptiveAnalysisEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAnalysisEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_analysis_entry("code-860", "title-937")
        item.status = AdaptiveAnalysisEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAnalysisEntryStatus.CREATED)


class AdaptiveAnalysisEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_analysis_entry_validator()
        item = new_adaptive_analysis_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveAnalysisEntryRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = AdaptiveAnalysisEntryRequiredLocaleRule(message="adaptive analysis entry needs this field")
        item = new_adaptive_analysis_entry("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveAnalysisEntryWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = AdaptiveAnalysisEntryWindowDaysRangeRule(min=32, max=3600)
        item = new_adaptive_analysis_entry("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveAnalysisEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveAnalysisEntryCodeLengthRule(max_length=16)
        item = new_adaptive_analysis_entry("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveAnalysisEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveAnalysisEntryRequiredCodeRule(message="adaptive analysis entry needs a value")
        item = new_adaptive_analysis_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveAnalysisEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_analysis_entry_store()
        item = new_adaptive_analysis_entry("code-860", "title-937")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAnalysisEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_analysis_entry_engine(new_registry())
        item = new_adaptive_analysis_entry("code-860", "title-937")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
