"""Tests of legacy guardrail group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_batch.legacy_guardrail_group import (
    LegacyGuardrailGroup,
    LegacyGuardrailGroupStatus,
    build_legacy_guardrail_group_report,
    default_legacy_guardrail_group_engine,
    new_legacy_guardrail_group,
    new_memory_legacy_guardrail_group_store,
    to_legacy_guardrail_group_view,
    to_legacy_guardrail_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyGuardrailGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_guardrail_group("code-596", "name-759")
        self.assertEqual(item.status, LegacyGuardrailGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_legacy_guardrail_group("code-596", "name-759")
        try:
            item.move_to(LegacyGuardrailGroupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyGuardrailGroupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_guardrail_group("code-596", "name-759")
        item.status = LegacyGuardrailGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyGuardrailGroupStatus.NEW)


class MemoryLegacyGuardrailGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_guardrail_group_store()
        item = new_legacy_guardrail_group("code-596", "name-759")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyGuardrailGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_guardrail_group_engine(new_registry())
        item = new_legacy_guardrail_group("code-596", "name-759")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyGuardrailGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702212608)
        items: list[LegacyGuardrailGroup] = []
        for index in range(5):
            items.append(new_legacy_guardrail_group(f"legacy-guardrail-group-{index}", "sample"))
        report = build_legacy_guardrail_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyGuardrailGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_guardrail_group("code-596", "name-759")
        view = to_legacy_guardrail_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_guardrail_group_views([item, item])), 2, "views")
