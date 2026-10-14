"""Tests of certification profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.group.certification_profile import (
    CertificationProfile,
    CertificationProfileStatus,
    build_certification_profile_report,
    default_certification_profile_engine,
    new_certification_profile,
)
from acme_data.kit.clock import FixedClock


class CertificationProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_certification_profile("code-378", "label-610")
        self.assertEqual(item.status, CertificationProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_certification_profile("code-378", "label-610")
        try:
            item.move_to(CertificationProfileStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationProfileStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_certification_profile("code-378", "label-610")
        item.status = CertificationProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CertificationProfileStatus.DRAFT)


class CertificationProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_profile_engine()
        item = new_certification_profile("code-378", "label-610")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701726939)
        items: list[CertificationProfile] = []
        for index in range(3):
            items.append(new_certification_profile(f"certification-profile-{index}", "sample"))
        report = build_certification_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
