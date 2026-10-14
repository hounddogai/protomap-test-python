"""Tests of consent request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.request.consent_request import (
    ConsentRequestStatus,
    default_consent_request_engine,
    new_consent_request,
    new_memory_consent_request_store,
    to_consent_request_view,
    to_consent_request_views,
)


class ConsentRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consent_request("code-669", "label-414")
        self.assertEqual(item.status, ConsentRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_consent_request("code-669", "label-414")
        try:
            item.move_to(ConsentRequestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentRequestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consent_request("code-669", "label-414")
        item.status = ConsentRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsentRequestStatus.DRAFT)


class MemoryConsentRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_request_store()
        item = new_consent_request("code-669", "label-414")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_request_engine()
        item = new_consent_request("code-669", "label-414")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_request("code-669", "label-414")
        view = to_consent_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_request_views([item, item])), 2, "views")
