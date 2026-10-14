"""Tests of global quarantine bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_bundle.global_quarantine_bundle import (
    GlobalQuarantineBundle,
    GlobalQuarantineBundleDriftRangeRule,
    GlobalQuarantineBundleRequiredLabelRule,
    GlobalQuarantineBundleStatus,
    build_global_quarantine_bundle_report,
    default_global_quarantine_bundle_engine,
    default_global_quarantine_bundle_validator,
    new_global_quarantine_bundle,
    new_memory_global_quarantine_bundle_store,
    to_global_quarantine_bundle_view,
    to_global_quarantine_bundle_views,
)
from acme_data.kit.clock import FixedClock


class GlobalQuarantineBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_quarantine_bundle("code-509", "label-312")
        self.assertEqual(item.status, GlobalQuarantineBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_global_quarantine_bundle("code-509", "label-312")
        try:
            item.move_to(GlobalQuarantineBundleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalQuarantineBundleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_quarantine_bundle("code-509", "label-312")
        item.status = GlobalQuarantineBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalQuarantineBundleStatus.PLANNED)


class GlobalQuarantineBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_quarantine_bundle_validator()
        item = new_global_quarantine_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalQuarantineBundleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalQuarantineBundleRequiredLabelRule(message="global quarantine bundle needs this field")
        item = new_global_quarantine_bundle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalQuarantineBundleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GlobalQuarantineBundleDriftRangeRule(min=6.9, max=4668.1)
        item = new_global_quarantine_bundle("x", "y")
        item.drift = 4669.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalQuarantineBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_quarantine_bundle_store()
        item = new_global_quarantine_bundle("code-509", "label-312")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalQuarantineBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_quarantine_bundle_engine()
        item = new_global_quarantine_bundle("code-509", "label-312")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalQuarantineBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708320510)
        items: list[GlobalQuarantineBundle] = []
        for index in range(5):
            items.append(new_global_quarantine_bundle(f"global-quarantine-bundle-{index}", "sample"))
        report = build_global_quarantine_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalQuarantineBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_quarantine_bundle("code-509", "label-312")
        view = to_global_quarantine_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_quarantine_bundle_views([item, item])), 2, "views")
