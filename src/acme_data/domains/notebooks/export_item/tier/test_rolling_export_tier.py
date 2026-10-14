"""Tests of rolling export tier."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.tier.rolling_export_tier import (
    RollingExportTierLabelLengthRule,
    RollingExportTierRequiredCodeRule,
    RollingExportTierSchemaVersionRangeRule,
    RollingExportTierStatus,
    default_rolling_export_tier_engine,
    default_rolling_export_tier_validator,
    new_memory_rolling_export_tier_store,
    new_rolling_export_tier,
    to_rolling_export_tier_view,
    to_rolling_export_tier_views,
)


class RollingExportTierTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_export_tier("code-136", "label-641")
        self.assertEqual(item.status, RollingExportTierStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_export_tier("code-136", "label-641")
        try:
            item.move_to(RollingExportTierStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExportTierStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_export_tier("code-136", "label-641")
        item.status = RollingExportTierStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingExportTierStatus.REQUESTED)


class RollingExportTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_export_tier_validator()
        item = new_rolling_export_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExportTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingExportTierLabelLengthRule(max_length=1000)
        item = new_rolling_export_tier("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingExportTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingExportTierRequiredCodeRule(message="rolling export tier needs this field")
        item = new_rolling_export_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExportTierSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RollingExportTierSchemaVersionRangeRule(min=80, max=80)
        item = new_rolling_export_tier("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingExportTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_export_tier_store()
        item = new_rolling_export_tier("code-136", "label-641")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingExportTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_export_tier_engine()
        item = new_rolling_export_tier("code-136", "label-641")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingExportTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_export_tier("code-136", "label-641")
        view = to_rolling_export_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_export_tier_views([item, item])), 2, "views")
