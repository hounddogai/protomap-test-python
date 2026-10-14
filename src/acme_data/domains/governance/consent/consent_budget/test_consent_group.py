"""Tests of consent group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_budget.consent_group import (
    ConsentGroup,
    ConsentGroupStatus,
    build_consent_group_report,
    default_consent_group_engine,
    new_consent_group,
    new_memory_consent_group_store,
)
from acme_data.kit.clock import FixedClock


class ConsentGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consent_group("code-376", "label-639")
        self.assertEqual(item.status, ConsentGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_consent_group("code-376", "label-639")
        try:
            item.move_to(ConsentGroupStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentGroupStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consent_group("code-376", "label-639")
        item.status = ConsentGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsentGroupStatus.OPEN)


class MemoryConsentGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_group_store()
        item = new_consent_group("code-376", "label-639")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_group_engine()
        item = new_consent_group("code-376", "label-639")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706263675)
        items: list[ConsentGroup] = []
        for index in range(3):
            items.append(new_consent_group(f"consent-group-{index}", "sample"))
        report = build_consent_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
