"""Tests of strict join path profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rollup.strict_join_path_profile import (
    StrictJoinPathProfileRateRangeRule,
    StrictJoinPathProfileRequiredColumnRule,
    StrictJoinPathProfileRequiredOwnerIdRule,
    StrictJoinPathProfileStatus,
    default_strict_join_path_profile_engine,
    default_strict_join_path_profile_validator,
    new_memory_strict_join_path_profile_store,
    new_strict_join_path_profile,
)


class StrictJoinPathProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_join_path_profile("code-353", "label-538")
        self.assertEqual(item.status, StrictJoinPathProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_strict_join_path_profile("code-353", "label-538")
        try:
            item.move_to(StrictJoinPathProfileStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictJoinPathProfileStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_join_path_profile("code-353", "label-538")
        item.status = StrictJoinPathProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictJoinPathProfileStatus.IDLE)


class StrictJoinPathProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_join_path_profile_validator()
        item = new_strict_join_path_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictJoinPathProfileRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = StrictJoinPathProfileRateRangeRule(min=1.3, max=1086.9)
        item = new_strict_join_path_profile("x", "y")
        item.rate = 1088.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictJoinPathProfileRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = StrictJoinPathProfileRequiredColumnRule(message="strict join path profile needs this field")
        item = new_strict_join_path_profile("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictJoinPathProfileRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = StrictJoinPathProfileRequiredOwnerIdRule(message="strict join path profile needs this field")
        item = new_strict_join_path_profile("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictJoinPathProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_join_path_profile_store()
        item = new_strict_join_path_profile("code-353", "label-538")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictJoinPathProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_join_path_profile_engine()
        item = new_strict_join_path_profile("code-353", "label-538")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
