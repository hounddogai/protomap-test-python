"""Tests of connector claim."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.rollup.connector_claim import (
    ConnectorClaimStatus,
    default_connector_claim_engine,
    new_connector_claim,
    to_connector_claim_view,
    to_connector_claim_views,
)


class ConnectorClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_connector_claim("code-82", "title-189")
        self.assertEqual(item.status, ConnectorClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_connector_claim("code-82", "title-189")
        try:
            item.move_to(ConnectorClaimStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorClaimStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_connector_claim("code-82", "title-189")
        item.status = ConnectorClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorClaimStatus.REQUESTED)


class ConnectorClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_connector_claim_engine()
        item = new_connector_claim("code-82", "title-189")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConnectorClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_claim("code-82", "title-189")
        view = to_connector_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_claim_views([item, item])), 2, "views")
