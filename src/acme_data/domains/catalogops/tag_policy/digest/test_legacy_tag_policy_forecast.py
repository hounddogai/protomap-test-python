"""Tests of legacy tag policy forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.digest.legacy_tag_policy_forecast import (
    LegacyTagPolicyForecastStatus,
    default_legacy_tag_policy_forecast_engine,
    new_legacy_tag_policy_forecast,
    to_legacy_tag_policy_forecast_view,
    to_legacy_tag_policy_forecast_views,
)
from acme_data.kit.flags import new_registry


class LegacyTagPolicyForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_tag_policy_forecast("code-28", "label-51")
        self.assertEqual(item.status, LegacyTagPolicyForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_tag_policy_forecast("code-28", "label-51")
        try:
            item.move_to(LegacyTagPolicyForecastStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTagPolicyForecastStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_tag_policy_forecast("code-28", "label-51")
        item.status = LegacyTagPolicyForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTagPolicyForecastStatus.PLANNED)


class LegacyTagPolicyForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_tag_policy_forecast_engine(new_registry())
        item = new_legacy_tag_policy_forecast("code-28", "label-51")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyTagPolicyForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_tag_policy_forecast("code-28", "label-51")
        view = to_legacy_tag_policy_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_tag_policy_forecast_views([item, item])), 2, "views")
