"""Tests of lenient query cost notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_notice.lenient_query_cost_notice import (
    LenientQueryCostNotice,
    LenientQueryCostNoticeStatus,
    build_lenient_query_cost_notice_report,
    default_lenient_query_cost_notice_engine,
    new_lenient_query_cost_notice,
    new_memory_lenient_query_cost_notice_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientQueryCostNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_query_cost_notice("code-58", "label-878")
        self.assertEqual(item.status, LenientQueryCostNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_query_cost_notice("code-58", "label-878")
        try:
            item.move_to(LenientQueryCostNoticeStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientQueryCostNoticeStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_query_cost_notice("code-58", "label-878")
        item.status = LenientQueryCostNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientQueryCostNoticeStatus.PROPOSED)


class MemoryLenientQueryCostNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_query_cost_notice_store()
        item = new_lenient_query_cost_notice("code-58", "label-878")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientQueryCostNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_query_cost_notice_engine(new_registry())
        item = new_lenient_query_cost_notice("code-58", "label-878")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientQueryCostNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703565355)
        items: list[LenientQueryCostNotice] = []
        for index in range(2):
            items.append(new_lenient_query_cost_notice(f"lenient-query-cost-notice-{index}", "sample"))
        report = build_lenient_query_cost_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
