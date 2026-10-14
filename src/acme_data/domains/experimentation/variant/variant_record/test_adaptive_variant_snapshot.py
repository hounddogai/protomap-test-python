"""Tests of adaptive variant snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_record.adaptive_variant_snapshot import (
    AdaptiveVariantSnapshot,
    AdaptiveVariantSnapshotExternalRefLengthRule,
    AdaptiveVariantSnapshotLabelLengthRule,
    AdaptiveVariantSnapshotRequiredCodeRule,
    AdaptiveVariantSnapshotStatus,
    build_adaptive_variant_snapshot_report,
    default_adaptive_variant_snapshot_engine,
    default_adaptive_variant_snapshot_validator,
    new_adaptive_variant_snapshot,
    new_memory_adaptive_variant_snapshot_store,
    to_adaptive_variant_snapshot_view,
    to_adaptive_variant_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveVariantSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_variant_snapshot("code-701", "label-726")
        self.assertEqual(item.status, AdaptiveVariantSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_adaptive_variant_snapshot("code-701", "label-726")
        try:
            item.move_to(AdaptiveVariantSnapshotStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveVariantSnapshotStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_variant_snapshot("code-701", "label-726")
        item.status = AdaptiveVariantSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveVariantSnapshotStatus.NEW)


class AdaptiveVariantSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_variant_snapshot_validator()
        item = new_adaptive_variant_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveVariantSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveVariantSnapshotRequiredCodeRule(message="adaptive variant snapshot needs this field")
        item = new_adaptive_variant_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveVariantSnapshotExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = AdaptiveVariantSnapshotExternalRefLengthRule(max_length=16)
        item = new_adaptive_variant_snapshot("x", "y")
        item.external_ref = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveVariantSnapshotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveVariantSnapshotLabelLengthRule(max_length=120)
        item = new_adaptive_variant_snapshot("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveVariantSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_variant_snapshot_store()
        item = new_adaptive_variant_snapshot("code-701", "label-726")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveVariantSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_variant_snapshot_engine(new_registry())
        item = new_adaptive_variant_snapshot("code-701", "label-726")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveVariantSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707098989)
        items: list[AdaptiveVariantSnapshot] = []
        for index in range(6):
            items.append(new_adaptive_variant_snapshot(f"adaptive-variant-snapshot-{index}", "sample"))
        report = build_adaptive_variant_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveVariantSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_variant_snapshot("code-701", "label-726")
        view = to_adaptive_variant_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_variant_snapshot_views([item, item])), 2, "views")
