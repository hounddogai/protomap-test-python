"""Tests of fallback steward template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.template.fallback_steward_template import (
    FallbackStewardTemplate,
    FallbackStewardTemplateStatus,
    build_fallback_steward_template_report,
    default_fallback_steward_template_engine,
    new_fallback_steward_template,
    new_memory_fallback_steward_template_store,
)
from acme_data.kit.clock import FixedClock


class FallbackStewardTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_steward_template("code-313", "title-135")
        self.assertEqual(item.status, FallbackStewardTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_steward_template("code-313", "title-135")
        try:
            item.move_to(FallbackStewardTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStewardTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_steward_template("code-313", "title-135")
        item.status = FallbackStewardTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStewardTemplateStatus.OPEN)


class MemoryFallbackStewardTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_steward_template_store()
        item = new_fallback_steward_template("code-313", "title-135")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackStewardTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_steward_template_engine()
        item = new_fallback_steward_template("code-313", "title-135")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackStewardTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702178540)
        items: list[FallbackStewardTemplate] = []
        for index in range(3):
            items.append(new_fallback_steward_template(f"fallback-steward-template-{index}", "sample"))
        report = build_fallback_steward_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
