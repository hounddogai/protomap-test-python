"""Tests of manual incident profile."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.request.manual_incident_profile import (
    ManualIncidentProfileStatus,
    new_manual_incident_profile,
    new_memory_manual_incident_profile_store,
    to_manual_incident_profile_view,
    to_manual_incident_profile_views,
)


class ManualIncidentProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_incident_profile("code-428", "title-23")
        self.assertEqual(item.status, ManualIncidentProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_incident_profile("code-428", "title-23")
        try:
            item.move_to(ManualIncidentProfileStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualIncidentProfileStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_incident_profile("code-428", "title-23")
        item.status = ManualIncidentProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualIncidentProfileStatus.PROPOSED)


class MemoryManualIncidentProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_incident_profile_store()
        item = new_manual_incident_profile("code-428", "title-23")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualIncidentProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_incident_profile("code-428", "title-23")
        view = to_manual_incident_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_incident_profile_views([item, item])), 2, "views")
