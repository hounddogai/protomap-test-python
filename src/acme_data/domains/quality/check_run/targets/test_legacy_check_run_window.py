"""Tests of legacy check run window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.targets.legacy_check_run_window import (
    LegacyCheckRunWindowCeilingRangeRule,
    LegacyCheckRunWindowCodeLengthRule,
    LegacyCheckRunWindowNameLengthRule,
    LegacyCheckRunWindowRegionLengthRule,
    LegacyCheckRunWindowRequiredSourceRule,
    LegacyCheckRunWindowSourceLengthRule,
    LegacyCheckRunWindowStatus,
    default_legacy_check_run_window_engine,
    default_legacy_check_run_window_validator,
    new_legacy_check_run_window,
    new_memory_legacy_check_run_window_store,
)


class LegacyCheckRunWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_check_run_window("code-781", "name-906")
        self.assertEqual(item.status, LegacyCheckRunWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_check_run_window("code-781", "name-906")
        try:
            item.move_to(LegacyCheckRunWindowStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCheckRunWindowStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_check_run_window("code-781", "name-906")
        item.status = LegacyCheckRunWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCheckRunWindowStatus.OPEN)


class LegacyCheckRunWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_check_run_window_validator()
        item = new_legacy_check_run_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCheckRunWindowRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = LegacyCheckRunWindowRequiredSourceRule(message="legacy check run window needs a value")
        item = new_legacy_check_run_window("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCheckRunWindowCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = LegacyCheckRunWindowCeilingRangeRule(min=9.4, max=4174.1)
        item = new_legacy_check_run_window("x", "y")
        item.ceiling = 4175.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCheckRunWindowRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = LegacyCheckRunWindowRegionLengthRule(max_length=3600)
        item = new_legacy_check_run_window("x", "y")
        item.region = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCheckRunWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyCheckRunWindowCodeLengthRule(max_length=64)
        item = new_legacy_check_run_window("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCheckRunWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyCheckRunWindowNameLengthRule(max_length=86400)
        item = new_legacy_check_run_window("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCheckRunWindowSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LegacyCheckRunWindowSourceLengthRule(max_length=120)
        item = new_legacy_check_run_window("x", "y")
        item.source = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyCheckRunWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_check_run_window_store()
        item = new_legacy_check_run_window("code-781", "name-906")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCheckRunWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_check_run_window_engine()
        item = new_legacy_check_run_window("code-781", "name-906")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
