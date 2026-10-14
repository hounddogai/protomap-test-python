"""Tests of fallback glossary term forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.adjustment.fallback_glossary_term_forecast import (
    FallbackGlossaryTermForecastStatus,
    new_fallback_glossary_term_forecast,
    to_fallback_glossary_term_forecast_view,
    to_fallback_glossary_term_forecast_views,
)


class FallbackGlossaryTermForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_glossary_term_forecast("code-634", "title-172")
        self.assertEqual(item.status, FallbackGlossaryTermForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_glossary_term_forecast("code-634", "title-172")
        try:
            item.move_to(FallbackGlossaryTermForecastStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackGlossaryTermForecastStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_glossary_term_forecast("code-634", "title-172")
        item.status = FallbackGlossaryTermForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackGlossaryTermForecastStatus.REQUESTED)


class FallbackGlossaryTermForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_glossary_term_forecast("code-634", "title-172")
        view = to_fallback_glossary_term_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_glossary_term_forecast_views([item, item])), 2, "views")
