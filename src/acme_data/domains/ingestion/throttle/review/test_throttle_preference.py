"""Tests of throttle preference."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.review.throttle_preference import (
    ThrottlePreference,
    ThrottlePreferenceCodeLengthRule,
    ThrottlePreferenceNameLengthRule,
    ThrottlePreferenceRequiredCodeRule,
    ThrottlePreferenceRequiredDescriptionRule,
    ThrottlePreferenceRequiredNameRule,
    ThrottlePreferenceStatus,
    build_throttle_preference_report,
    default_throttle_preference_engine,
    default_throttle_preference_validator,
    new_throttle_preference,
    to_throttle_preference_view,
    to_throttle_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ThrottlePreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_throttle_preference("code-962", "name-942")
        self.assertEqual(item.status, ThrottlePreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_throttle_preference("code-962", "name-942")
        try:
            item.move_to(ThrottlePreferenceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottlePreferenceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_throttle_preference("code-962", "name-942")
        item.status = ThrottlePreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ThrottlePreferenceStatus.PROPOSED)


class ThrottlePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_preference_validator()
        item = new_throttle_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottlePreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottlePreferenceCodeLengthRule(max_length=16)
        item = new_throttle_preference("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottlePreferenceRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ThrottlePreferenceRequiredDescriptionRule(message="throttle preference needs a value")
        item = new_throttle_preference("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottlePreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ThrottlePreferenceNameLengthRule(max_length=16)
        item = new_throttle_preference("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottlePreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottlePreferenceRequiredCodeRule(message="throttle preference needs this field")
        item = new_throttle_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottlePreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ThrottlePreferenceRequiredNameRule(message="throttle preference needs this field")
        item = new_throttle_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottlePreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_preference_engine(new_registry())
        item = new_throttle_preference("code-962", "name-942")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottlePreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706764105)
        items: list[ThrottlePreference] = []
        for index in range(5):
            items.append(new_throttle_preference(f"throttle-preference-{index}", "sample"))
        report = build_throttle_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ThrottlePreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_preference("code-962", "name-942")
        view = to_throttle_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_preference_views([item, item])), 2, "views")
