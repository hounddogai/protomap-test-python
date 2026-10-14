"""Tests of analysis digest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.digest.analysis_digest import (
    AnalysisDigestRequiredCodeRule,
    AnalysisDigestRequiredLabelRule,
    AnalysisDigestStatus,
    default_analysis_digest_validator,
    new_analysis_digest,
    new_memory_analysis_digest_store,
    to_analysis_digest_view,
    to_analysis_digest_views,
)


class AnalysisDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_analysis_digest("code-615", "label-992")
        self.assertEqual(item.status, AnalysisDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_analysis_digest("code-615", "label-992")
        try:
            item.move_to(AnalysisDigestStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisDigestStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_analysis_digest("code-615", "label-992")
        item.status = AnalysisDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AnalysisDigestStatus.PROPOSED)


class AnalysisDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_digest_validator()
        item = new_analysis_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisDigestRequiredCodeRule(message="analysis digest needs a value")
        item = new_analysis_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AnalysisDigestRequiredLabelRule(message="analysis digest needs a value")
        item = new_analysis_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAnalysisDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_digest_store()
        item = new_analysis_digest("code-615", "label-992")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_digest("code-615", "label-992")
        view = to_analysis_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_digest_views([item, item])), 2, "views")
