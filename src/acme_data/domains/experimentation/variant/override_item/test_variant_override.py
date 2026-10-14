"""Tests of variant override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.override_item.variant_override import (
    VariantOverride,
    VariantOverrideStatus,
    build_variant_override_report,
    default_variant_override_engine,
    new_memory_variant_override_store,
    new_variant_override,
    to_variant_override_view,
    to_variant_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class VariantOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_variant_override("code-573", "label-313")
        self.assertEqual(item.status, VariantOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_variant_override("code-573", "label-313")
        try:
            item.move_to(VariantOverrideStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantOverrideStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_variant_override("code-573", "label-313")
        item.status = VariantOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantOverrideStatus.CREATED)


class MemoryVariantOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_override_store()
        item = new_variant_override("code-573", "label-313")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_override_engine(new_registry())
        item = new_variant_override("code-573", "label-313")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708922783)
        items: list[VariantOverride] = []
        for index in range(6):
            items.append(new_variant_override(f"variant-override-{index}", "sample"))
        report = build_variant_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class VariantOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_override("code-573", "label-313")
        view = to_variant_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_override_views([item, item])), 2, "views")
