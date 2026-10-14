"""Tests of rolling certification manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.mapping.rolling_certification_manifest import (
    RollingCertificationManifestStatus,
    new_rolling_certification_manifest,
    to_rolling_certification_manifest_view,
    to_rolling_certification_manifest_views,
)


class RollingCertificationManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_certification_manifest("code-173", "name-537")
        self.assertEqual(item.status, RollingCertificationManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_rolling_certification_manifest("code-173", "name-537")
        try:
            item.move_to(RollingCertificationManifestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCertificationManifestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_certification_manifest("code-173", "name-537")
        item.status = RollingCertificationManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingCertificationManifestStatus.OPEN)


class RollingCertificationManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_certification_manifest("code-173", "name-537")
        view = to_rolling_certification_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_certification_manifest_views([item, item])), 2, "views")
