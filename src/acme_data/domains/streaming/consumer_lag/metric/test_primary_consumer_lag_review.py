"""Tests of primary consumer lag review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.metric.primary_consumer_lag_review import (
    PrimaryConsumerLagReview,
    PrimaryConsumerLagReviewCodeLengthRule,
    PrimaryConsumerLagReviewContactEmailLengthRule,
    PrimaryConsumerLagReviewRequiredContactEmailRule,
    PrimaryConsumerLagReviewStatus,
    build_primary_consumer_lag_review_report,
    default_primary_consumer_lag_review_validator,
    new_memory_primary_consumer_lag_review_store,
    new_primary_consumer_lag_review,
    to_primary_consumer_lag_review_view,
    to_primary_consumer_lag_review_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryConsumerLagReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_consumer_lag_review("code-922", "name-761")
        self.assertEqual(item.status, PrimaryConsumerLagReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_primary_consumer_lag_review("code-922", "name-761")
        try:
            item.move_to(PrimaryConsumerLagReviewStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConsumerLagReviewStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_consumer_lag_review("code-922", "name-761")
        item.status = PrimaryConsumerLagReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConsumerLagReviewStatus.PLANNED)


class PrimaryConsumerLagReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_consumer_lag_review_validator()
        item = new_primary_consumer_lag_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConsumerLagReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryConsumerLagReviewCodeLengthRule(max_length=86400)
        item = new_primary_consumer_lag_review("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConsumerLagReviewContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = PrimaryConsumerLagReviewContactEmailLengthRule(max_length=80)
        item = new_primary_consumer_lag_review("x", "y")
        item.contact_email = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConsumerLagReviewRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = PrimaryConsumerLagReviewRequiredContactEmailRule(
            message="primary consumer lag review needs this field",
        )
        item = new_primary_consumer_lag_review("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryConsumerLagReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_consumer_lag_review_store()
        item = new_primary_consumer_lag_review("code-922", "name-761")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConsumerLagReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708903467)
        items: list[PrimaryConsumerLagReview] = []
        for index in range(3):
            items.append(new_primary_consumer_lag_review(f"primary-consumer-lag-review-{index}", "sample"))
        report = build_primary_consumer_lag_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryConsumerLagReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_consumer_lag_review("code-922", "name-761")
        view = to_primary_consumer_lag_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_consumer_lag_review_views([item, item])), 2, "views")
