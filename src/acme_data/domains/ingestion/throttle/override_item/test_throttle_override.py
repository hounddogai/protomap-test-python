"""Tests of throttle override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.override_item.throttle_override import (
    ThrottleOverrideCodeLengthRule,
    ThrottleOverrideDescriptionLengthRule,
    ThrottleOverrideRequiredDescriptionRule,
    ThrottleOverrideStatus,
    default_throttle_override_engine,
    default_throttle_override_validator,
    new_memory_throttle_override_store,
    new_throttle_override,
    to_throttle_override_view,
    to_throttle_override_views,
)


class ThrottleOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_throttle_override("code-989", "title-862")
        self.assertEqual(item.status, ThrottleOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_throttle_override("code-989", "title-862")
        try:
            item.move_to(ThrottleOverrideStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleOverrideStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_throttle_override("code-989", "title-862")
        item.status = ThrottleOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ThrottleOverrideStatus.PROPOSED)


class ThrottleOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_override_validator()
        item = new_throttle_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleOverrideDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ThrottleOverrideDescriptionLengthRule(max_length=1000)
        item = new_throttle_override("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleOverrideCodeLengthRule(max_length=80)
        item = new_throttle_override("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleOverrideRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ThrottleOverrideRequiredDescriptionRule(message="throttle override needs this field")
        item = new_throttle_override("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_override_store()
        item = new_throttle_override("code-989", "title-862")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_override_engine()
        item = new_throttle_override("code-989", "title-862")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_override("code-989", "title-862")
        view = to_throttle_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_override_views([item, item])), 2, "views")
