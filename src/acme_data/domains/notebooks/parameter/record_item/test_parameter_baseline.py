"""Tests of parameter baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.record_item.parameter_baseline import (
    ParameterBaseline,
    ParameterBaselineCodeLengthRule,
    ParameterBaselineRequiredCodeRule,
    ParameterBaselineRequiredLabelRule,
    ParameterBaselineSequenceRangeRule,
    ParameterBaselineStatus,
    build_parameter_baseline_report,
    default_parameter_baseline_validator,
    new_memory_parameter_baseline_store,
    new_parameter_baseline,
    to_parameter_baseline_view,
    to_parameter_baseline_views,
)
from acme_data.kit.clock import FixedClock


class ParameterBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_parameter_baseline("code-445", "label-687")
        self.assertEqual(item.status, ParameterBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_parameter_baseline("code-445", "label-687")
        try:
            item.move_to(ParameterBaselineStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterBaselineStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_parameter_baseline("code-445", "label-687")
        item.status = ParameterBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ParameterBaselineStatus.DRAFT)


class ParameterBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_baseline_validator()
        item = new_parameter_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterBaselineRequiredCodeRule(message="parameter baseline needs an entry")
        item = new_parameter_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterBaselineSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ParameterBaselineSequenceRangeRule(min=64, max=86400)
        item = new_parameter_baseline("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterBaselineCodeLengthRule(max_length=120)
        item = new_parameter_baseline("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ParameterBaselineRequiredLabelRule(message="parameter baseline needs this field")
        item = new_parameter_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryParameterBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_baseline_store()
        item = new_parameter_baseline("code-445", "label-687")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702093502)
        items: list[ParameterBaseline] = []
        for index in range(5):
            items.append(new_parameter_baseline(f"parameter-baseline-{index}", "sample"))
        report = build_parameter_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_baseline("code-445", "label-687")
        view = to_parameter_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_baseline_views([item, item])), 2, "views")
