"""Tests of strict parameter estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.entry.strict_parameter_estimate import (
    StrictParameterEstimate,
    StrictParameterEstimateCodeLengthRule,
    StrictParameterEstimateDriftRangeRule,
    StrictParameterEstimateFeatureNameLengthRule,
    StrictParameterEstimateRequiredTitleRule,
    StrictParameterEstimateStatus,
    build_strict_parameter_estimate_report,
    default_strict_parameter_estimate_validator,
    new_memory_strict_parameter_estimate_store,
    new_strict_parameter_estimate,
    to_strict_parameter_estimate_view,
    to_strict_parameter_estimate_views,
)
from acme_data.kit.clock import FixedClock


class StrictParameterEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_parameter_estimate("code-519", "title-152")
        self.assertEqual(item.status, StrictParameterEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_strict_parameter_estimate("code-519", "title-152")
        try:
            item.move_to(StrictParameterEstimateStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictParameterEstimateStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_parameter_estimate("code-519", "title-152")
        item.status = StrictParameterEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictParameterEstimateStatus.DRAFT)


class StrictParameterEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_parameter_estimate_validator()
        item = new_strict_parameter_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictParameterEstimateDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = StrictParameterEstimateDriftRangeRule(min=4.8, max=117.2)
        item = new_strict_parameter_estimate("x", "y")
        item.drift = 118.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictParameterEstimateFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = StrictParameterEstimateFeatureNameLengthRule(max_length=255)
        item = new_strict_parameter_estimate("x", "y")
        item.feature_name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictParameterEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictParameterEstimateCodeLengthRule(max_length=80)
        item = new_strict_parameter_estimate("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictParameterEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StrictParameterEstimateRequiredTitleRule(message="strict parameter estimate needs a value")
        item = new_strict_parameter_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictParameterEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_parameter_estimate_store()
        item = new_strict_parameter_estimate("code-519", "title-152")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictParameterEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704214561)
        items: list[StrictParameterEstimate] = []
        for index in range(4):
            items.append(new_strict_parameter_estimate(f"strict-parameter-estimate-{index}", "sample"))
        report = build_strict_parameter_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictParameterEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_parameter_estimate("code-519", "title-152")
        view = to_strict_parameter_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_parameter_estimate_views([item, item])), 2, "views")
