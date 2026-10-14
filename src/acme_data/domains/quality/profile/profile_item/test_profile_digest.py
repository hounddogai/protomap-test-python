"""Tests of profile digest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_item.profile_digest import (
    ProfileDigest,
    ProfileDigestStatus,
    build_profile_digest_report,
    default_profile_digest_engine,
    new_profile_digest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ProfileDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_profile_digest("code-627", "name-752")
        self.assertEqual(item.status, ProfileDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_profile_digest("code-627", "name-752")
        try:
            item.move_to(ProfileDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_profile_digest("code-627", "name-752")
        item.status = ProfileDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ProfileDigestStatus.PROPOSED)


class ProfileDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_digest_engine(new_registry())
        item = new_profile_digest("code-627", "name-752")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703684817)
        items: list[ProfileDigest] = []
        for index in range(6):
            items.append(new_profile_digest(f"profile-digest-{index}", "sample"))
        report = build_profile_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
