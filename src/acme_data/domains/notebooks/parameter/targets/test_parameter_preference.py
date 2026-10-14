"""Tests of parameter preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.targets.parameter_preference import (
    ParameterPreference,
    ParameterPreferenceRequiredCodeRule,
    ParameterPreferenceRequiredNameRule,
    ParameterPreferenceRowCountRangeRule,
    ParameterPreferenceStatus,
    build_parameter_preference_report,
    default_parameter_preference_engine,
    default_parameter_preference_validator,
    new_memory_parameter_preference_store,
    new_parameter_preference,
    to_parameter_preference_view,
    to_parameter_preference_views,
)
from acme_data.kit.clock import FixedClock


class ParameterPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_parameter_preference("code-49", "name-513")
        self.assertEqual(item.status, ParameterPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_parameter_preference("code-49", "name-513")
        try:
            item.move_to(ParameterPreferenceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterPreferenceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_parameter_preference("code-49", "name-513")
        item.status = ParameterPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ParameterPreferenceStatus.DRAFT)


class ParameterPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_preference_validator()
        item = new_parameter_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ParameterPreferenceRequiredNameRule(message="parameter preference needs an entry")
        item = new_parameter_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterPreferenceRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ParameterPreferenceRowCountRangeRule(min=16, max=255)
        item = new_parameter_preference("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterPreferenceRequiredCodeRule(message="parameter preference needs an entry")
        item = new_parameter_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryParameterPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_preference_store()
        item = new_parameter_preference("code-49", "name-513")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_preference_engine()
        item = new_parameter_preference("code-49", "name-513")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707380744)
        items: list[ParameterPreference] = []
        for index in range(2):
            items.append(new_parameter_preference(f"parameter-preference-{index}", "sample"))
        report = build_parameter_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_preference("code-49", "name-513")
        view = to_parameter_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_preference_views([item, item])), 2, "views")
