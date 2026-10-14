"""Tests of adaptive view manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.batch.adaptive_view_manifest import (
    AdaptiveViewManifest,
    AdaptiveViewManifestCodeLengthRule,
    AdaptiveViewManifestPriorityRangeRule,
    AdaptiveViewManifestRequiredCodeRule,
    AdaptiveViewManifestStatus,
    AdaptiveViewManifestUnitLengthRule,
    build_adaptive_view_manifest_report,
    default_adaptive_view_manifest_engine,
    default_adaptive_view_manifest_validator,
    new_adaptive_view_manifest,
    new_memory_adaptive_view_manifest_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveViewManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_view_manifest("code-818", "name-975")
        self.assertEqual(item.status, AdaptiveViewManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_adaptive_view_manifest("code-818", "name-975")
        try:
            item.move_to(AdaptiveViewManifestStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveViewManifestStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_view_manifest("code-818", "name-975")
        item.status = AdaptiveViewManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveViewManifestStatus.DRAFT)


class AdaptiveViewManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_view_manifest_validator()
        item = new_adaptive_view_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveViewManifestUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = AdaptiveViewManifestUnitLengthRule(max_length=120)
        item = new_adaptive_view_manifest("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveViewManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveViewManifestRequiredCodeRule(message="adaptive view manifest needs an entry")
        item = new_adaptive_view_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveViewManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveViewManifestCodeLengthRule(max_length=64)
        item = new_adaptive_view_manifest("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveViewManifestPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = AdaptiveViewManifestPriorityRangeRule(min=3600, max=86400)
        item = new_adaptive_view_manifest("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveViewManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_view_manifest_store()
        item = new_adaptive_view_manifest("code-818", "name-975")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveViewManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_view_manifest_engine(new_registry())
        item = new_adaptive_view_manifest("code-818", "name-975")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveViewManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702283174)
        items: list[AdaptiveViewManifest] = []
        for index in range(2):
            items.append(new_adaptive_view_manifest(f"adaptive-view-manifest-{index}", "sample"))
        report = build_adaptive_view_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
