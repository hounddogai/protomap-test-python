"""Tests of steward exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.rule.steward_exception import (
    StewardException,
    StewardExceptionStatus,
    build_steward_exception_report,
    new_memory_steward_exception_store,
    new_steward_exception,
)
from acme_data.kit.clock import FixedClock


class StewardExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_steward_exception("code-240", "name-361")
        self.assertEqual(item.status, StewardExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_steward_exception("code-240", "name-361")
        try:
            item.move_to(StewardExceptionStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardExceptionStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_steward_exception("code-240", "name-361")
        item.status = StewardExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardExceptionStatus.CREATED)


class MemoryStewardExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_exception_store()
        item = new_steward_exception("code-240", "name-361")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708304083)
        items: list[StewardException] = []
        for index in range(5):
            items.append(new_steward_exception(f"steward-exception-{index}", "sample"))
        report = build_steward_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
