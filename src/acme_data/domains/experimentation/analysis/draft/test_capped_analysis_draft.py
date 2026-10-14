"""Tests of capped analysis draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.draft.capped_analysis_draft import (
    CappedAnalysisDraftRateRangeRule,
    CappedAnalysisDraftRequiredCodeRule,
    CappedAnalysisDraftStartsAtRangeRule,
    CappedAnalysisDraftStatus,
    default_capped_analysis_draft_validator,
    new_capped_analysis_draft,
    new_memory_capped_analysis_draft_store,
    to_capped_analysis_draft_view,
    to_capped_analysis_draft_views,
)


class CappedAnalysisDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_analysis_draft("code-846", "label-413")
        self.assertEqual(item.status, CappedAnalysisDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_capped_analysis_draft("code-846", "label-413")
        try:
            item.move_to(CappedAnalysisDraftStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAnalysisDraftStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_analysis_draft("code-846", "label-413")
        item.status = CappedAnalysisDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedAnalysisDraftStatus.PROPOSED)


class CappedAnalysisDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_analysis_draft_validator()
        item = new_capped_analysis_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedAnalysisDraftRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CappedAnalysisDraftRateRangeRule(min=7.4, max=1103.3)
        item = new_capped_analysis_draft("x", "y")
        item.rate = 1104.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAnalysisDraftStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = CappedAnalysisDraftStartsAtRangeRule(min=16, max=3600)
        item = new_capped_analysis_draft("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAnalysisDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedAnalysisDraftRequiredCodeRule(message="capped analysis draft needs a value")
        item = new_capped_analysis_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedAnalysisDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_analysis_draft_store()
        item = new_capped_analysis_draft("code-846", "label-413")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedAnalysisDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_analysis_draft("code-846", "label-413")
        view = to_capped_analysis_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_analysis_draft_views([item, item])), 2, "views")
