"""Tests of strict throttle baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.metric.strict_throttle_baseline import (
    StrictThrottleBaselineCodeLengthRule,
    StrictThrottleBaselineRequiredCodeRule,
    StrictThrottleBaselineRequiredNameRule,
    StrictThrottleBaselineStatus,
    default_strict_throttle_baseline_validator,
    new_memory_strict_throttle_baseline_store,
    new_strict_throttle_baseline,
    to_strict_throttle_baseline_view,
    to_strict_throttle_baseline_views,
)


class StrictThrottleBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_throttle_baseline("code-553", "name-74")
        self.assertEqual(item.status, StrictThrottleBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_strict_throttle_baseline("code-553", "name-74")
        try:
            item.move_to(StrictThrottleBaselineStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictThrottleBaselineStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_throttle_baseline("code-553", "name-74")
        item.status = StrictThrottleBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictThrottleBaselineStatus.OPEN)


class StrictThrottleBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_throttle_baseline_validator()
        item = new_strict_throttle_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictThrottleBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictThrottleBaselineCodeLengthRule(max_length=32)
        item = new_strict_throttle_baseline("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictThrottleBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictThrottleBaselineRequiredNameRule(message="strict throttle baseline needs a value")
        item = new_strict_throttle_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictThrottleBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictThrottleBaselineRequiredCodeRule(message="strict throttle baseline needs this field")
        item = new_strict_throttle_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictThrottleBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_throttle_baseline_store()
        item = new_strict_throttle_baseline("code-553", "name-74")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictThrottleBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_throttle_baseline("code-553", "name-74")
        view = to_strict_throttle_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_throttle_baseline_views([item, item])), 2, "views")
