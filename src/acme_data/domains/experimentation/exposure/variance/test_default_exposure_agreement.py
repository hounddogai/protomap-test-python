"""Tests of default exposure agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.variance.default_exposure_agreement import (
    DefaultExposureAgreementStatus,
    default_default_exposure_agreement_engine,
    new_default_exposure_agreement,
    to_default_exposure_agreement_view,
    to_default_exposure_agreement_views,
)
from acme_data.kit.flags import new_registry


class DefaultExposureAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_exposure_agreement("code-755", "title-884")
        self.assertEqual(item.status, DefaultExposureAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_exposure_agreement("code-755", "title-884")
        try:
            item.move_to(DefaultExposureAgreementStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExposureAgreementStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_exposure_agreement("code-755", "title-884")
        item.status = DefaultExposureAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultExposureAgreementStatus.PROPOSED)


class DefaultExposureAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_exposure_agreement_engine(new_registry())
        item = new_default_exposure_agreement("code-755", "title-884")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultExposureAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_exposure_agreement("code-755", "title-884")
        view = to_default_exposure_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_exposure_agreement_views([item, item])), 2, "views")
