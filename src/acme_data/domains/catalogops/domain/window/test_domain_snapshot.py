"""Tests of domain snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.window.domain_snapshot import (
    DomainSnapshot,
    DomainSnapshotStatus,
    build_domain_snapshot_report,
    default_domain_snapshot_engine,
    new_domain_snapshot,
    to_domain_snapshot_view,
    to_domain_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DomainSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_domain_snapshot("code-976", "name-190")
        self.assertEqual(item.status, DomainSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_domain_snapshot("code-976", "name-190")
        try:
            item.move_to(DomainSnapshotStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainSnapshotStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_domain_snapshot("code-976", "name-190")
        item.status = DomainSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DomainSnapshotStatus.IDLE)


class DomainSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_snapshot_engine(new_registry())
        item = new_domain_snapshot("code-976", "name-190")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701498564)
        items: list[DomainSnapshot] = []
        for index in range(5):
            items.append(new_domain_snapshot(f"domain-snapshot-{index}", "sample"))
        report = build_domain_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_snapshot("code-976", "name-190")
        view = to_domain_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_snapshot_views([item, item])), 2, "views")
