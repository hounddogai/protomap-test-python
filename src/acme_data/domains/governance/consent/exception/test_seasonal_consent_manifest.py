"""Tests of seasonal consent manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.exception.seasonal_consent_manifest import (
    SeasonalConsentManifestStatus,
    default_seasonal_consent_manifest_engine,
    new_seasonal_consent_manifest,
    to_seasonal_consent_manifest_view,
    to_seasonal_consent_manifest_views,
)


class SeasonalConsentManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_consent_manifest("code-155", "label-480")
        self.assertEqual(item.status, SeasonalConsentManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_consent_manifest("code-155", "label-480")
        try:
            item.move_to(SeasonalConsentManifestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConsentManifestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_consent_manifest("code-155", "label-480")
        item.status = SeasonalConsentManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConsentManifestStatus.PROPOSED)


class SeasonalConsentManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_consent_manifest_engine()
        item = new_seasonal_consent_manifest("code-155", "label-480")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalConsentManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_consent_manifest("code-155", "label-480")
        view = to_seasonal_consent_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_consent_manifest_views([item, item])), 2, "views")
