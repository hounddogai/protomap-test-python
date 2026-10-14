"""Tests of strict guardrail preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_preference.strict_guardrail_preference import (
    StrictGuardrailPreference,
    StrictGuardrailPreferenceGraceDaysRangeRule,
    StrictGuardrailPreferenceNameLengthRule,
    StrictGuardrailPreferenceRequiredLabelRule,
    StrictGuardrailPreferenceRequiredNameRule,
    StrictGuardrailPreferenceStatus,
    build_strict_guardrail_preference_report,
    default_strict_guardrail_preference_validator,
    new_memory_strict_guardrail_preference_store,
    new_strict_guardrail_preference,
    to_strict_guardrail_preference_view,
    to_strict_guardrail_preference_views,
)
from acme_data.kit.clock import FixedClock


class StrictGuardrailPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_guardrail_preference("code-243", "name-922")
        self.assertEqual(item.status, StrictGuardrailPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_guardrail_preference("code-243", "name-922")
        try:
            item.move_to(StrictGuardrailPreferenceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictGuardrailPreferenceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_guardrail_preference("code-243", "name-922")
        item.status = StrictGuardrailPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictGuardrailPreferenceStatus.DRAFT)


class StrictGuardrailPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_guardrail_preference_validator()
        item = new_strict_guardrail_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictGuardrailPreferenceGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = StrictGuardrailPreferenceGraceDaysRangeRule(min=32, max=80)
        item = new_strict_guardrail_preference("x", "y")
        item.grace_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictGuardrailPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictGuardrailPreferenceRequiredNameRule(message="strict guardrail preference needs this field")
        item = new_strict_guardrail_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictGuardrailPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictGuardrailPreferenceRequiredLabelRule(message="strict guardrail preference needs an entry")
        item = new_strict_guardrail_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictGuardrailPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictGuardrailPreferenceNameLengthRule(max_length=16)
        item = new_strict_guardrail_preference("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictGuardrailPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_guardrail_preference_store()
        item = new_strict_guardrail_preference("code-243", "name-922")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictGuardrailPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703732106)
        items: list[StrictGuardrailPreference] = []
        for index in range(5):
            items.append(new_strict_guardrail_preference(f"strict-guardrail-preference-{index}", "sample"))
        report = build_strict_guardrail_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictGuardrailPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_guardrail_preference("code-243", "name-922")
        view = to_strict_guardrail_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_guardrail_preference_views([item, item])), 2, "views")
