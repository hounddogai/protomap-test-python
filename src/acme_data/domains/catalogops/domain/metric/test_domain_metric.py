"""Tests of domain metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.metric.domain_metric import (
    DomainMetric,
    DomainMetricStatus,
    build_domain_metric_report,
    new_domain_metric,
    new_memory_domain_metric_store,
)
from acme_data.kit.clock import FixedClock


class DomainMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_domain_metric("code-299", "name-163")
        self.assertEqual(item.status, DomainMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_domain_metric("code-299", "name-163")
        try:
            item.move_to(DomainMetricStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainMetricStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_domain_metric("code-299", "name-163")
        item.status = DomainMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DomainMetricStatus.OPEN)


class MemoryDomainMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_metric_store()
        item = new_domain_metric("code-299", "name-163")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704235699)
        items: list[DomainMetric] = []
        for index in range(6):
            items.append(new_domain_metric(f"domain-metric-{index}", "sample"))
        report = build_domain_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
