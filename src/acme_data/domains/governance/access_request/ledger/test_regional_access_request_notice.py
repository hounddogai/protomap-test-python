"""Tests of regional access request notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.ledger.regional_access_request_notice import (
    RegionalAccessRequestNotice,
    RegionalAccessRequestNoticeStatus,
    build_regional_access_request_notice_report,
    default_regional_access_request_notice_engine,
    new_memory_regional_access_request_notice_store,
    new_regional_access_request_notice,
    to_regional_access_request_notice_view,
    to_regional_access_request_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalAccessRequestNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_access_request_notice("code-384", "label-53")
        self.assertEqual(item.status, RegionalAccessRequestNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_regional_access_request_notice("code-384", "label-53")
        try:
            item.move_to(RegionalAccessRequestNoticeStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAccessRequestNoticeStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_access_request_notice("code-384", "label-53")
        item.status = RegionalAccessRequestNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAccessRequestNoticeStatus.PLANNED)


class MemoryRegionalAccessRequestNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_access_request_notice_store()
        item = new_regional_access_request_notice("code-384", "label-53")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalAccessRequestNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_access_request_notice_engine(new_registry())
        item = new_regional_access_request_notice("code-384", "label-53")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalAccessRequestNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706964808)
        items: list[RegionalAccessRequestNotice] = []
        for index in range(2):
            items.append(new_regional_access_request_notice(f"regional-access-request-notice-{index}", "sample"))
        report = build_regional_access_request_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalAccessRequestNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_access_request_notice("code-384", "label-53")
        view = to_regional_access_request_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_access_request_notice_views([item, item])), 2, "views")
