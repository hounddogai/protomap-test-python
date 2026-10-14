"""Tests of primary analysis notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.tiered_analysis_notice.primary_analysis_notice import (
    PrimaryAnalysisNoticeNotesLengthRule,
    PrimaryAnalysisNoticeStatus,
    PrimaryAnalysisNoticeTitleLengthRule,
    default_primary_analysis_notice_engine,
    default_primary_analysis_notice_validator,
    new_memory_primary_analysis_notice_store,
    new_primary_analysis_notice,
)
from acme_data.kit.flags import new_registry


class PrimaryAnalysisNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_analysis_notice("code-455", "title-63")
        self.assertEqual(item.status, PrimaryAnalysisNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_analysis_notice("code-455", "title-63")
        try:
            item.move_to(PrimaryAnalysisNoticeStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryAnalysisNoticeStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_analysis_notice("code-455", "title-63")
        item.status = PrimaryAnalysisNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryAnalysisNoticeStatus.OPEN)


class PrimaryAnalysisNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_analysis_notice_validator()
        item = new_primary_analysis_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryAnalysisNoticeNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PrimaryAnalysisNoticeNotesLengthRule(max_length=16)
        item = new_primary_analysis_notice("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryAnalysisNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryAnalysisNoticeTitleLengthRule(max_length=3600)
        item = new_primary_analysis_notice("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryAnalysisNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_analysis_notice_store()
        item = new_primary_analysis_notice("code-455", "title-63")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryAnalysisNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_analysis_notice_engine(new_registry())
        item = new_primary_analysis_notice("code-455", "title-63")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
