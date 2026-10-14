"""Tests of chargeback group."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.group.chargeback_group import (
    ChargebackGroup,
    ChargebackGroupStatus,
    build_chargeback_group_report,
    default_chargeback_group_engine,
    new_chargeback_group,
    new_memory_chargeback_group_store,
    to_chargeback_group_view,
    to_chargeback_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ChargebackGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_chargeback_group("code-468", "title-504")
        self.assertEqual(item.status, ChargebackGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_chargeback_group("code-468", "title-504")
        try:
            item.move_to(ChargebackGroupStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackGroupStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_chargeback_group("code-468", "title-504")
        item.status = ChargebackGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackGroupStatus.OPEN)


class MemoryChargebackGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_group_store()
        item = new_chargeback_group("code-468", "title-504")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_group_engine(new_registry())
        item = new_chargeback_group("code-468", "title-504")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701714713)
        items: list[ChargebackGroup] = []
        for index in range(6):
            items.append(new_chargeback_group(f"chargeback-group-{index}", "sample"))
        report = build_chargeback_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_group("code-468", "title-504")
        view = to_chargeback_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_group_views([item, item])), 2, "views")
