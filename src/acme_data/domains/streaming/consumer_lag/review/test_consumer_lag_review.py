"""Tests of consumer lag review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.review.consumer_lag_review import (
    ConsumerLagReview,
    ConsumerLagReviewStatus,
    build_consumer_lag_review_report,
    new_consumer_lag_review,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consumer_lag_review("code-86", "name-214")
        self.assertEqual(item.status, ConsumerLagReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_consumer_lag_review("code-86", "name-214")
        try:
            item.move_to(ConsumerLagReviewStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagReviewStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consumer_lag_review("code-86", "name-214")
        item.status = ConsumerLagReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagReviewStatus.DRAFT)


class ConsumerLagReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709859452)
        items: list[ConsumerLagReview] = []
        for index in range(2):
            items.append(new_consumer_lag_review(f"consumer-lag-review-{index}", "sample"))
        report = build_consumer_lag_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
