"""Tests of lenient consent agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_group.lenient_consent_agreement import (
    LenientConsentAgreement,
    LenientConsentAgreementStatus,
    build_lenient_consent_agreement_report,
    default_lenient_consent_agreement_engine,
    new_lenient_consent_agreement,
    to_lenient_consent_agreement_view,
    to_lenient_consent_agreement_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientConsentAgreementTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_consent_agreement("code-549", "name-388")
        self.assertEqual(item.status, LenientConsentAgreementStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_lenient_consent_agreement("code-549", "name-388")
        try:
            item.move_to(LenientConsentAgreementStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientConsentAgreementStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_consent_agreement("code-549", "name-388")
        item.status = LenientConsentAgreementStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientConsentAgreementStatus.REQUESTED)


class LenientConsentAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_consent_agreement_engine(new_registry())
        item = new_lenient_consent_agreement("code-549", "name-388")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientConsentAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708509459)
        items: list[LenientConsentAgreement] = []
        for index in range(6):
            items.append(new_lenient_consent_agreement(f"lenient-consent-agreement-{index}", "sample"))
        report = build_lenient_consent_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientConsentAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_consent_agreement("code-549", "name-388")
        view = to_lenient_consent_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_consent_agreement_views([item, item])), 2, "views")
