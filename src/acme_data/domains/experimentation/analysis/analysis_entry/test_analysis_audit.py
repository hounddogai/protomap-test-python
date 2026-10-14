"""Tests of analysis audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_entry.analysis_audit import (
    AnalysisAuditStatus,
    new_analysis_audit,
    to_analysis_audit_view,
    to_analysis_audit_views,
)


class AnalysisAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_analysis_audit("code-210", "name-834")
        self.assertEqual(item.status, AnalysisAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_analysis_audit("code-210", "name-834")
        try:
            item.move_to(AnalysisAuditStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisAuditStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_analysis_audit("code-210", "name-834")
        item.status = AnalysisAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisAuditStatus.CREATED)


class AnalysisAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_audit("code-210", "name-834")
        view = to_analysis_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_audit_views([item, item])), 2, "views")
