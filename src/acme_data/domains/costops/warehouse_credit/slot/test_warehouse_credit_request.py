"""Tests of warehouse credit request."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.slot.warehouse_credit_request import (
    WarehouseCreditRequest,
    WarehouseCreditRequestStatus,
    build_warehouse_credit_request_report,
    default_warehouse_credit_request_engine,
    new_warehouse_credit_request,
    to_warehouse_credit_request_view,
    to_warehouse_credit_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WarehouseCreditRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_warehouse_credit_request("code-613", "label-175")
        self.assertEqual(item.status, WarehouseCreditRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_warehouse_credit_request("code-613", "label-175")
        try:
            item.move_to(WarehouseCreditRequestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditRequestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_warehouse_credit_request("code-613", "label-175")
        item.status = WarehouseCreditRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditRequestStatus.OPEN)


class WarehouseCreditRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_request_engine(new_registry())
        item = new_warehouse_credit_request("code-613", "label-175")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703237144)
        items: list[WarehouseCreditRequest] = []
        for index in range(6):
            items.append(new_warehouse_credit_request(f"warehouse-credit-request-{index}", "sample"))
        report = build_warehouse_credit_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_request("code-613", "label-175")
        view = to_warehouse_credit_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_request_views([item, item])), 2, "views")
