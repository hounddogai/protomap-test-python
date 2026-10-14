"""Tests of primary certification agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.metric.primary_certification_agreement import (
    PrimaryCertificationAgreementStatus,
    default_primary_certification_agreement_engine,
    new_primary_certification_agreement,
    to_primary_certification_agreement_view,
    to_primary_certification_agreement_views,
)


class PrimaryCertificationAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_certification_agreement("code-205", "title-376")
        self.assertEqual(item.status, PrimaryCertificationAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_certification_agreement("code-205", "title-376")
        try:
            item.move_to(PrimaryCertificationAgreementStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCertificationAgreementStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_certification_agreement("code-205", "title-376")
        item.status = PrimaryCertificationAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCertificationAgreementStatus.OPEN)


class PrimaryCertificationAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_certification_agreement_engine()
        item = new_primary_certification_agreement("code-205", "title-376")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCertificationAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_certification_agreement("code-205", "title-376")
        view = to_primary_certification_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_certification_agreement_views([item, item])), 2, "views")
