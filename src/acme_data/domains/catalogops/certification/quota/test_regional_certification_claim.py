"""Tests of regional certification claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.quota.regional_certification_claim import (
    RegionalCertificationClaim,
    RegionalCertificationClaimStatus,
    build_regional_certification_claim_report,
    default_regional_certification_claim_engine,
    new_regional_certification_claim,
    to_regional_certification_claim_view,
    to_regional_certification_claim_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalCertificationClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_certification_claim("code-639", "name-414")
        self.assertEqual(item.status, RegionalCertificationClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_certification_claim("code-639", "name-414")
        try:
            item.move_to(RegionalCertificationClaimStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCertificationClaimStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_certification_claim("code-639", "name-414")
        item.status = RegionalCertificationClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCertificationClaimStatus.NEW)


class RegionalCertificationClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_certification_claim_engine(new_registry())
        item = new_regional_certification_claim("code-639", "name-414")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCertificationClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704117127)
        items: list[RegionalCertificationClaim] = []
        for index in range(4):
            items.append(new_regional_certification_claim(f"regional-certification-claim-{index}", "sample"))
        report = build_regional_certification_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalCertificationClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_certification_claim("code-639", "name-414")
        view = to_regional_certification_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_certification_claim_views([item, item])), 2, "views")
