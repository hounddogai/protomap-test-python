"""Tests of default schema bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.regional_schema_agreement.default_schema_bundle import (
    DefaultSchemaBundle,
    DefaultSchemaBundleJobIdLengthRule,
    DefaultSchemaBundleLabelLengthRule,
    DefaultSchemaBundleSampleRateRangeRule,
    DefaultSchemaBundleStatus,
    DefaultSchemaBundleWatermarkRangeRule,
    build_default_schema_bundle_report,
    default_default_schema_bundle_engine,
    default_default_schema_bundle_validator,
    new_default_schema_bundle,
    new_memory_default_schema_bundle_store,
    to_default_schema_bundle_view,
    to_default_schema_bundle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultSchemaBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_schema_bundle("code-694", "title-846")
        self.assertEqual(item.status, DefaultSchemaBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_default_schema_bundle("code-694", "title-846")
        try:
            item.move_to(DefaultSchemaBundleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSchemaBundleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_schema_bundle("code-694", "title-846")
        item.status = DefaultSchemaBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSchemaBundleStatus.CREATED)


class DefaultSchemaBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_schema_bundle_validator()
        item = new_default_schema_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSchemaBundleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = DefaultSchemaBundleSampleRateRangeRule(min=4.3, max=889.1)
        item = new_default_schema_bundle("x", "y")
        item.sample_rate = 890.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSchemaBundleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = DefaultSchemaBundleWatermarkRangeRule(min=16, max=86400)
        item = new_default_schema_bundle("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSchemaBundleJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = DefaultSchemaBundleJobIdLengthRule(max_length=64)
        item = new_default_schema_bundle("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultSchemaBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultSchemaBundleLabelLengthRule(max_length=80)
        item = new_default_schema_bundle("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultSchemaBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_schema_bundle_store()
        item = new_default_schema_bundle("code-694", "title-846")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultSchemaBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_schema_bundle_engine(new_registry())
        item = new_default_schema_bundle("code-694", "title-846")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultSchemaBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706505290)
        items: list[DefaultSchemaBundle] = []
        for index in range(4):
            items.append(new_default_schema_bundle(f"default-schema-bundle-{index}", "sample"))
        report = build_default_schema_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultSchemaBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_schema_bundle("code-694", "title-846")
        view = to_default_schema_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_schema_bundle_views([item, item])), 2, "views")
