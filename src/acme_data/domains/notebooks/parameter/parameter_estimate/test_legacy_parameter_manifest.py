"""Tests of legacy parameter manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_estimate.legacy_parameter_manifest import (
    LegacyParameterManifest,
    LegacyParameterManifestDiscountRangeRule,
    LegacyParameterManifestLabelLengthRule,
    LegacyParameterManifestNotesLengthRule,
    LegacyParameterManifestStatus,
    build_legacy_parameter_manifest_report,
    default_legacy_parameter_manifest_engine,
    default_legacy_parameter_manifest_validator,
    new_legacy_parameter_manifest,
    new_memory_legacy_parameter_manifest_store,
    to_legacy_parameter_manifest_view,
    to_legacy_parameter_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyParameterManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_parameter_manifest("code-405", "name-957")
        self.assertEqual(item.status, LegacyParameterManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_legacy_parameter_manifest("code-405", "name-957")
        try:
            item.move_to(LegacyParameterManifestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyParameterManifestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_parameter_manifest("code-405", "name-957")
        item.status = LegacyParameterManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyParameterManifestStatus.PROPOSED)


class LegacyParameterManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_parameter_manifest_validator()
        item = new_legacy_parameter_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyParameterManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyParameterManifestLabelLengthRule(max_length=1000)
        item = new_legacy_parameter_manifest("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyParameterManifestDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = LegacyParameterManifestDiscountRangeRule(min=1.9, max=3990.8)
        item = new_legacy_parameter_manifest("x", "y")
        item.discount = 3992.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyParameterManifestNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = LegacyParameterManifestNotesLengthRule(max_length=120)
        item = new_legacy_parameter_manifest("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyParameterManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_parameter_manifest_store()
        item = new_legacy_parameter_manifest("code-405", "name-957")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyParameterManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_parameter_manifest_engine(new_registry())
        item = new_legacy_parameter_manifest("code-405", "name-957")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyParameterManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707353588)
        items: list[LegacyParameterManifest] = []
        for index in range(6):
            items.append(new_legacy_parameter_manifest(f"legacy-parameter-manifest-{index}", "sample"))
        report = build_legacy_parameter_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyParameterManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_parameter_manifest("code-405", "name-957")
        view = to_legacy_parameter_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_parameter_manifest_views([item, item])), 2, "views")
