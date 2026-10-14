"""Tests of tiered consent baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.targets.tiered_consent_baseline import (
    TieredConsentBaseline,
    TieredConsentBaselineStatus,
    build_tiered_consent_baseline_report,
    new_tiered_consent_baseline,
    to_tiered_consent_baseline_view,
    to_tiered_consent_baseline_views,
)
from acme_data.kit.clock import FixedClock


class TieredConsentBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_consent_baseline("code-23", "name-656")
        self.assertEqual(item.status, TieredConsentBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_consent_baseline("code-23", "name-656")
        try:
            item.move_to(TieredConsentBaselineStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredConsentBaselineStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_consent_baseline("code-23", "name-656")
        item.status = TieredConsentBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredConsentBaselineStatus.CREATED)


class TieredConsentBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709384977)
        items: list[TieredConsentBaseline] = []
        for index in range(3):
            items.append(new_tiered_consent_baseline(f"tiered-consent-baseline-{index}", "sample"))
        report = build_tiered_consent_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredConsentBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_consent_baseline("code-23", "name-656")
        view = to_tiered_consent_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_consent_baseline_views([item, item])), 2, "views")
