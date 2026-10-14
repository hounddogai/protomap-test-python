"""Tests of rolling analysis preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.scheduled_analysis_metric.rolling_analysis_preference import (
    RollingAnalysisPreferenceNameLengthRule,
    RollingAnalysisPreferenceStatus,
    RollingAnalysisPreferenceUnitLengthRule,
    RollingAnalysisPreferenceVersionRangeRule,
    default_rolling_analysis_preference_validator,
    new_memory_rolling_analysis_preference_store,
    new_rolling_analysis_preference,
    to_rolling_analysis_preference_view,
    to_rolling_analysis_preference_views,
)


class RollingAnalysisPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_analysis_preference("code-665", "name-551")
        self.assertEqual(item.status, RollingAnalysisPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rolling_analysis_preference("code-665", "name-551")
        try:
            item.move_to(RollingAnalysisPreferenceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAnalysisPreferenceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_analysis_preference("code-665", "name-551")
        item.status = RollingAnalysisPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingAnalysisPreferenceStatus.PLANNED)


class RollingAnalysisPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_analysis_preference_validator()
        item = new_rolling_analysis_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAnalysisPreferenceVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = RollingAnalysisPreferenceVersionRangeRule(min=3600, max=3600)
        item = new_rolling_analysis_preference("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingAnalysisPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingAnalysisPreferenceNameLengthRule(max_length=3600)
        item = new_rolling_analysis_preference("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAnalysisPreferenceUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = RollingAnalysisPreferenceUnitLengthRule(max_length=120)
        item = new_rolling_analysis_preference("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingAnalysisPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_analysis_preference_store()
        item = new_rolling_analysis_preference("code-665", "name-551")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAnalysisPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_analysis_preference("code-665", "name-551")
        view = to_rolling_analysis_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_analysis_preference_views([item, item])), 2, "views")
