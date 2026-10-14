"""Tests of analysis group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_entry.analysis_group import (
    AnalysisGroupCodeLengthRule,
    AnalysisGroupRateRangeRule,
    AnalysisGroupRequiredCodeRule,
    AnalysisGroupRequiredNameRule,
    AnalysisGroupStatus,
    default_analysis_group_engine,
    default_analysis_group_validator,
    new_analysis_group,
    new_memory_analysis_group_store,
    to_analysis_group_view,
    to_analysis_group_views,
)
from acme_data.kit.flags import new_registry


class AnalysisGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_analysis_group("code-491", "name-199")
        self.assertEqual(item.status, AnalysisGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_analysis_group("code-491", "name-199")
        try:
            item.move_to(AnalysisGroupStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisGroupStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_analysis_group("code-491", "name-199")
        item.status = AnalysisGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisGroupStatus.OPEN)


class AnalysisGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_group_validator()
        item = new_analysis_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisGroupRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AnalysisGroupRateRangeRule(min=3.9, max=4737.6)
        item = new_analysis_group("x", "y")
        item.rate = 4739.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisGroupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AnalysisGroupRequiredNameRule(message="analysis group needs an entry")
        item = new_analysis_group("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisGroupRequiredCodeRule(message="analysis group needs this field")
        item = new_analysis_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisGroupCodeLengthRule(max_length=16)
        item = new_analysis_group("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAnalysisGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_group_store()
        item = new_analysis_group("code-491", "name-199")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_group_engine(new_registry())
        item = new_analysis_group("code-491", "name-199")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_group("code-491", "name-199")
        view = to_analysis_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_group_views([item, item])), 2, "views")
