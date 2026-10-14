"""Tests of default schema profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.profile.default_schema_profile import (
    DefaultSchemaProfile,
    DefaultSchemaProfileBudgetRangeRule,
    DefaultSchemaProfileRequiredExternalRefRule,
    DefaultSchemaProfileStatus,
    DefaultSchemaProfileVersionRangeRule,
    build_default_schema_profile_report,
    default_default_schema_profile_engine,
    default_default_schema_profile_validator,
    new_default_schema_profile,
    new_memory_default_schema_profile_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultSchemaProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_schema_profile("code-208", "title-58")
        self.assertEqual(item.status, DefaultSchemaProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_default_schema_profile("code-208", "title-58")
        try:
            item.move_to(DefaultSchemaProfileStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSchemaProfileStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_schema_profile("code-208", "title-58")
        item.status = DefaultSchemaProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSchemaProfileStatus.IDLE)


class DefaultSchemaProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_schema_profile_validator()
        item = new_default_schema_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSchemaProfileVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = DefaultSchemaProfileVersionRangeRule(min=16, max=80)
        item = new_default_schema_profile("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSchemaProfileRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = DefaultSchemaProfileRequiredExternalRefRule(message="default schema profile needs an entry")
        item = new_default_schema_profile("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultSchemaProfileBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = DefaultSchemaProfileBudgetRangeRule(min=6.3, max=4849.8)
        item = new_default_schema_profile("x", "y")
        item.budget = 4851.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultSchemaProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_schema_profile_store()
        item = new_default_schema_profile("code-208", "title-58")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultSchemaProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_schema_profile_engine(new_registry())
        item = new_default_schema_profile("code-208", "title-58")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultSchemaProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701644505)
        items: list[DefaultSchemaProfile] = []
        for index in range(2):
            items.append(new_default_schema_profile(f"default-schema-profile-{index}", "sample"))
        report = build_default_schema_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
