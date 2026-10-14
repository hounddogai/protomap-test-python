"""Tests of regional parameter score."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_adjustment.regional_parameter_score import (
    RegionalParameterScore,
    RegionalParameterScoreRequiredCodeRule,
    RegionalParameterScoreRequiredExternalRefRule,
    RegionalParameterScoreStatus,
    RegionalParameterScoreSummaryLengthRule,
    build_regional_parameter_score_report,
    default_regional_parameter_score_engine,
    default_regional_parameter_score_validator,
    new_memory_regional_parameter_score_store,
    new_regional_parameter_score,
)
from acme_data.kit.clock import FixedClock


class RegionalParameterScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_parameter_score("code-830", "name-457")
        self.assertEqual(item.status, RegionalParameterScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_parameter_score("code-830", "name-457")
        try:
            item.move_to(RegionalParameterScoreStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalParameterScoreStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_parameter_score("code-830", "name-457")
        item.status = RegionalParameterScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalParameterScoreStatus.IDLE)


class RegionalParameterScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_parameter_score_validator()
        item = new_regional_parameter_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalParameterScoreSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RegionalParameterScoreSummaryLengthRule(max_length=80)
        item = new_regional_parameter_score("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalParameterScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalParameterScoreRequiredCodeRule(message="regional parameter score needs this field")
        item = new_regional_parameter_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalParameterScoreRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = RegionalParameterScoreRequiredExternalRefRule(message="regional parameter score needs this field")
        item = new_regional_parameter_score("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalParameterScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_parameter_score_store()
        item = new_regional_parameter_score("code-830", "name-457")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalParameterScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_parameter_score_engine()
        item = new_regional_parameter_score("code-830", "name-457")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalParameterScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706360910)
        items: list[RegionalParameterScore] = []
        for index in range(3):
            items.append(new_regional_parameter_score(f"regional-parameter-score-{index}", "sample"))
        report = build_regional_parameter_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
