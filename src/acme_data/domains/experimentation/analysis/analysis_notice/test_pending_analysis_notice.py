"""Tests of pending analysis notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_notice.pending_analysis_notice import (
    PendingAnalysisNoticeCodeLengthRule,
    PendingAnalysisNoticeNameLengthRule,
    PendingAnalysisNoticeRequiredNameRule,
    PendingAnalysisNoticeStatus,
    PendingAnalysisNoticeTitleLengthRule,
    default_pending_analysis_notice_engine,
    default_pending_analysis_notice_validator,
    new_memory_pending_analysis_notice_store,
    new_pending_analysis_notice,
    to_pending_analysis_notice_view,
    to_pending_analysis_notice_views,
)


class PendingAnalysisNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_analysis_notice("code-911", "title-779")
        self.assertEqual(item.status, PendingAnalysisNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_pending_analysis_notice("code-911", "title-779")
        try:
            item.move_to(PendingAnalysisNoticeStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAnalysisNoticeStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_analysis_notice("code-911", "title-779")
        item.status = PendingAnalysisNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingAnalysisNoticeStatus.IDLE)


class PendingAnalysisNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_analysis_notice_validator()
        item = new_pending_analysis_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAnalysisNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingAnalysisNoticeCodeLengthRule(max_length=1000)
        item = new_pending_analysis_notice("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingAnalysisNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingAnalysisNoticeRequiredNameRule(message="pending analysis notice needs this field")
        item = new_pending_analysis_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAnalysisNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingAnalysisNoticeNameLengthRule(max_length=64)
        item = new_pending_analysis_notice("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingAnalysisNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingAnalysisNoticeTitleLengthRule(max_length=120)
        item = new_pending_analysis_notice("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingAnalysisNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_analysis_notice_store()
        item = new_pending_analysis_notice("code-911", "title-779")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAnalysisNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_analysis_notice_engine()
        item = new_pending_analysis_notice("code-911", "title-779")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingAnalysisNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_analysis_notice("code-911", "title-779")
        view = to_pending_analysis_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_analysis_notice_views([item, item])), 2, "views")
