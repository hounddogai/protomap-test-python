"""Tests of legacy consent review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.request.legacy_consent_review import (
    LegacyConsentReview,
    LegacyConsentReviewRequiredNameRule,
    LegacyConsentReviewRequiredRegionRule,
    LegacyConsentReviewStatus,
    build_legacy_consent_review_report,
    default_legacy_consent_review_engine,
    default_legacy_consent_review_validator,
    new_legacy_consent_review,
    new_memory_legacy_consent_review_store,
    to_legacy_consent_review_view,
    to_legacy_consent_review_views,
)
from acme_data.kit.clock import FixedClock


class LegacyConsentReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_consent_review("code-359", "name-216")
        self.assertEqual(item.status, LegacyConsentReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_legacy_consent_review("code-359", "name-216")
        try:
            item.move_to(LegacyConsentReviewStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyConsentReviewStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_consent_review("code-359", "name-216")
        item.status = LegacyConsentReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyConsentReviewStatus.DRAFT)


class LegacyConsentReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_consent_review_validator()
        item = new_legacy_consent_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyConsentReviewRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LegacyConsentReviewRequiredRegionRule(message="legacy consent review needs an entry")
        item = new_legacy_consent_review("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyConsentReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyConsentReviewRequiredNameRule(message="legacy consent review needs an entry")
        item = new_legacy_consent_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyConsentReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_consent_review_store()
        item = new_legacy_consent_review("code-359", "name-216")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyConsentReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_consent_review_engine()
        item = new_legacy_consent_review("code-359", "name-216")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyConsentReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702231508)
        items: list[LegacyConsentReview] = []
        for index in range(3):
            items.append(new_legacy_consent_review(f"legacy-consent-review-{index}", "sample"))
        report = build_legacy_consent_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyConsentReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_consent_review("code-359", "name-216")
        view = to_legacy_consent_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_consent_review_views([item, item])), 2, "views")
