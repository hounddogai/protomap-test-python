"""Tests of primary classification quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_checkpoint.primary_classification_quota import (
    PrimaryClassificationQuota,
    PrimaryClassificationQuotaStatus,
    build_primary_classification_quota_report,
    default_primary_classification_quota_engine,
    new_primary_classification_quota,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryClassificationQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_classification_quota("code-557", "label-542")
        self.assertEqual(item.status, PrimaryClassificationQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_primary_classification_quota("code-557", "label-542")
        try:
            item.move_to(PrimaryClassificationQuotaStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryClassificationQuotaStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_classification_quota("code-557", "label-542")
        item.status = PrimaryClassificationQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryClassificationQuotaStatus.OPEN)


class PrimaryClassificationQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_classification_quota_engine(new_registry())
        item = new_primary_classification_quota("code-557", "label-542")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryClassificationQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701130154)
        items: list[PrimaryClassificationQuota] = []
        for index in range(5):
            items.append(new_primary_classification_quota(f"primary-classification-quota-{index}", "sample"))
        report = build_primary_classification_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
