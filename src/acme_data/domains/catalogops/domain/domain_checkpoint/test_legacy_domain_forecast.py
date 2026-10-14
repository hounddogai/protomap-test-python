"""Tests of legacy domain forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_checkpoint.legacy_domain_forecast import (
    LegacyDomainForecastStatus,
    new_legacy_domain_forecast,
    new_memory_legacy_domain_forecast_store,
    to_legacy_domain_forecast_view,
    to_legacy_domain_forecast_views,
)


class LegacyDomainForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_domain_forecast("code-246", "title-221")
        self.assertEqual(item.status, LegacyDomainForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_legacy_domain_forecast("code-246", "title-221")
        try:
            item.move_to(LegacyDomainForecastStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDomainForecastStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_domain_forecast("code-246", "title-221")
        item.status = LegacyDomainForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDomainForecastStatus.NEW)


class MemoryLegacyDomainForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_domain_forecast_store()
        item = new_legacy_domain_forecast("code-246", "title-221")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDomainForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_domain_forecast("code-246", "title-221")
        view = to_legacy_domain_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_domain_forecast_views([item, item])), 2, "views")
