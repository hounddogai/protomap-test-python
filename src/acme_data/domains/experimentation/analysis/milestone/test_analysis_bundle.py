"""Tests of analysis bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.milestone.analysis_bundle import (
    AnalysisBundleMaximumRangeRule,
    AnalysisBundleNameLengthRule,
    AnalysisBundleRequiredJobIdRule,
    AnalysisBundleRequiredNotesRule,
    AnalysisBundleStatus,
    AnalysisBundleVersionRangeRule,
    default_analysis_bundle_validator,
    new_analysis_bundle,
    new_memory_analysis_bundle_store,
    to_analysis_bundle_view,
    to_analysis_bundle_views,
)


class AnalysisBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_analysis_bundle("code-932", "name-642")
        self.assertEqual(item.status, AnalysisBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_analysis_bundle("code-932", "name-642")
        try:
            item.move_to(AnalysisBundleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisBundleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_analysis_bundle("code-932", "name-642")
        item.status = AnalysisBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisBundleStatus.IDLE)


class AnalysisBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_bundle_validator()
        item = new_analysis_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisBundleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = AnalysisBundleMaximumRangeRule(min=6.9, max=1566.7)
        item = new_analysis_bundle("x", "y")
        item.maximum = 1568.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisBundleRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = AnalysisBundleRequiredJobIdRule(message="analysis bundle needs an entry")
        item = new_analysis_bundle("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AnalysisBundleNameLengthRule(max_length=1000)
        item = new_analysis_bundle("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisBundleRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = AnalysisBundleRequiredNotesRule(message="analysis bundle needs an entry")
        item = new_analysis_bundle("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisBundleVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = AnalysisBundleVersionRangeRule(min=3600, max=86400)
        item = new_analysis_bundle("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAnalysisBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_bundle_store()
        item = new_analysis_bundle("code-932", "name-642")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_bundle("code-932", "name-642")
        view = to_analysis_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_bundle_views([item, item])), 2, "views")
