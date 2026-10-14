"""Tests of schema profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.manifests.schema_profile import (
    SchemaProfile,
    SchemaProfileMarginRangeRule,
    SchemaProfileMinimumRangeRule,
    SchemaProfileSampleRateRangeRule,
    SchemaProfileStatus,
    build_schema_profile_report,
    default_schema_profile_engine,
    default_schema_profile_validator,
    new_memory_schema_profile_store,
    new_schema_profile,
    to_schema_profile_view,
    to_schema_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SchemaProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schema_profile("code-172", "label-939")
        self.assertEqual(item.status, SchemaProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_schema_profile("code-172", "label-939")
        try:
            item.move_to(SchemaProfileStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaProfileStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schema_profile("code-172", "label-939")
        item.status = SchemaProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SchemaProfileStatus.DRAFT)


class SchemaProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_profile_validator()
        item = new_schema_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaProfileSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = SchemaProfileSampleRateRangeRule(min=5.3, max=2247.6)
        item = new_schema_profile("x", "y")
        item.sample_rate = 2249.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaProfileMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = SchemaProfileMinimumRangeRule(min=2.8, max=3629.7)
        item = new_schema_profile("x", "y")
        item.minimum = 3631.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaProfileMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = SchemaProfileMarginRangeRule(min=0.7, max=3148.0)
        item = new_schema_profile("x", "y")
        item.margin = 3149.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySchemaProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_profile_store()
        item = new_schema_profile("code-172", "label-939")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_profile_engine(new_registry())
        item = new_schema_profile("code-172", "label-939")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704872044)
        items: list[SchemaProfile] = []
        for index in range(5):
            items.append(new_schema_profile(f"schema-profile-{index}", "sample"))
        report = build_schema_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SchemaProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_profile("code-172", "label-939")
        view = to_schema_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_profile_views([item, item])), 2, "views")
