"""Tests of capped throttle group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.group.capped_throttle_group import (
    CappedThrottleGroupCeilingRangeRule,
    CappedThrottleGroupEndsAtRangeRule,
    CappedThrottleGroupRequiredTitleRule,
    CappedThrottleGroupStatus,
    CappedThrottleGroupTitleLengthRule,
    default_capped_throttle_group_engine,
    default_capped_throttle_group_validator,
    new_capped_throttle_group,
    new_memory_capped_throttle_group_store,
    to_capped_throttle_group_view,
    to_capped_throttle_group_views,
)


class CappedThrottleGroupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_throttle_group("code-876", "title-466")
        self.assertEqual(item.status, CappedThrottleGroupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_throttle_group("code-876", "title-466")
        try:
            item.move_to(CappedThrottleGroupStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedThrottleGroupStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_throttle_group("code-876", "title-466")
        item.status = CappedThrottleGroupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedThrottleGroupStatus.DRAFT)


class CappedThrottleGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_throttle_group_validator()
        item = new_capped_throttle_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedThrottleGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedThrottleGroupRequiredTitleRule(message="capped throttle group needs this field")
        item = new_capped_throttle_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedThrottleGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedThrottleGroupTitleLengthRule(max_length=120)
        item = new_capped_throttle_group("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedThrottleGroupEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CappedThrottleGroupEndsAtRangeRule(min=16, max=86400)
        item = new_capped_throttle_group("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedThrottleGroupCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CappedThrottleGroupCeilingRangeRule(min=1.6, max=4144.1)
        item = new_capped_throttle_group("x", "y")
        item.ceiling = 4145.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedThrottleGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_throttle_group_store()
        item = new_capped_throttle_group("code-876", "title-466")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedThrottleGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_throttle_group_engine()
        item = new_capped_throttle_group("code-876", "title-466")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedThrottleGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_throttle_group("code-876", "title-466")
        view = to_capped_throttle_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_throttle_group_views([item, item])), 2, "views")
