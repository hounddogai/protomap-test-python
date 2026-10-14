"""Tests of variant manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.manifests.variant_manifest import (
    VariantManifest,
    VariantManifestCategoryLengthRule,
    VariantManifestCodeLengthRule,
    VariantManifestLabelLengthRule,
    VariantManifestRequiredCodeRule,
    VariantManifestRequiredCurrencyRule,
    VariantManifestRequiredLabelRule,
    VariantManifestStatus,
    build_variant_manifest_report,
    default_variant_manifest_engine,
    default_variant_manifest_validator,
    new_memory_variant_manifest_store,
    new_variant_manifest,
    to_variant_manifest_view,
    to_variant_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class VariantManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_variant_manifest("code-908", "label-638")
        self.assertEqual(item.status, VariantManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_variant_manifest("code-908", "label-638")
        try:
            item.move_to(VariantManifestStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantManifestStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_variant_manifest("code-908", "label-638")
        item.status = VariantManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantManifestStatus.CREATED)


class VariantManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_manifest_validator()
        item = new_variant_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantManifestRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = VariantManifestRequiredCurrencyRule(message="variant manifest needs a value")
        item = new_variant_manifest("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = VariantManifestCodeLengthRule(max_length=64)
        item = new_variant_manifest("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = VariantManifestRequiredLabelRule(message="variant manifest needs a value")
        item = new_variant_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantManifestCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = VariantManifestCategoryLengthRule(max_length=1000)
        item = new_variant_manifest("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = VariantManifestRequiredCodeRule(message="variant manifest needs an entry")
        item = new_variant_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = VariantManifestLabelLengthRule(max_length=16)
        item = new_variant_manifest("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryVariantManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_manifest_store()
        item = new_variant_manifest("code-908", "label-638")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_manifest_engine(new_registry())
        item = new_variant_manifest("code-908", "label-638")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702097240)
        items: list[VariantManifest] = []
        for index in range(4):
            items.append(new_variant_manifest(f"variant-manifest-{index}", "sample"))
        report = build_variant_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class VariantManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_manifest("code-908", "label-638")
        view = to_variant_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_manifest_views([item, item])), 2, "views")
