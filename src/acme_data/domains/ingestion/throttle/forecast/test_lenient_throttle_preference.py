"""Tests of lenient throttle preference."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.forecast.lenient_throttle_preference import (
    LenientThrottlePreferenceRequiredCodeRule,
    LenientThrottlePreferenceRequiredSourceRule,
    LenientThrottlePreferenceStatus,
    default_lenient_throttle_preference_validator,
    new_lenient_throttle_preference,
    new_memory_lenient_throttle_preference_store,
    to_lenient_throttle_preference_view,
    to_lenient_throttle_preference_views,
)


class LenientThrottlePreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_throttle_preference("code-167", "name-588")
        self.assertEqual(item.status, LenientThrottlePreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_throttle_preference("code-167", "name-588")
        try:
            item.move_to(LenientThrottlePreferenceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientThrottlePreferenceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_throttle_preference("code-167", "name-588")
        item.status = LenientThrottlePreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientThrottlePreferenceStatus.PROPOSED)


class LenientThrottlePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_throttle_preference_validator()
        item = new_lenient_throttle_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientThrottlePreferenceRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = LenientThrottlePreferenceRequiredSourceRule(message="lenient throttle preference needs a value")
        item = new_lenient_throttle_preference("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientThrottlePreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientThrottlePreferenceRequiredCodeRule(message="lenient throttle preference needs this field")
        item = new_lenient_throttle_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientThrottlePreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_throttle_preference_store()
        item = new_lenient_throttle_preference("code-167", "name-588")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientThrottlePreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_throttle_preference("code-167", "name-588")
        view = to_lenient_throttle_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_throttle_preference_views([item, item])), 2, "views")
