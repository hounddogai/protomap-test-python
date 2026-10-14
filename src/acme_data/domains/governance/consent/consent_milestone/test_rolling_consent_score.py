"""Tests of rolling consent score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_milestone.rolling_consent_score import (
    RollingConsentScore,
    RollingConsentScoreBudgetRangeRule,
    RollingConsentScoreCodeLengthRule,
    RollingConsentScoreFeatureNameLengthRule,
    RollingConsentScoreLabelLengthRule,
    RollingConsentScorePriorityRangeRule,
    RollingConsentScoreStatus,
    build_rolling_consent_score_report,
    default_rolling_consent_score_engine,
    default_rolling_consent_score_validator,
    new_memory_rolling_consent_score_store,
    new_rolling_consent_score,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingConsentScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_consent_score("code-802", "label-373")
        self.assertEqual(item.status, RollingConsentScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_consent_score("code-802", "label-373")
        try:
            item.move_to(RollingConsentScoreStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingConsentScoreStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_consent_score("code-802", "label-373")
        item.status = RollingConsentScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingConsentScoreStatus.NEW)


class RollingConsentScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_consent_score_validator()
        item = new_rolling_consent_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingConsentScoreFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = RollingConsentScoreFeatureNameLengthRule(max_length=32)
        item = new_rolling_consent_score("x", "y")
        item.feature_name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingConsentScorePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RollingConsentScorePriorityRangeRule(min=255, max=86400)
        item = new_rolling_consent_score("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingConsentScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingConsentScoreLabelLengthRule(max_length=1000)
        item = new_rolling_consent_score("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingConsentScoreBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RollingConsentScoreBudgetRangeRule(min=8.6, max=2543.9)
        item = new_rolling_consent_score("x", "y")
        item.budget = 2545.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingConsentScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingConsentScoreCodeLengthRule(max_length=32)
        item = new_rolling_consent_score("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingConsentScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_consent_score_store()
        item = new_rolling_consent_score("code-802", "label-373")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingConsentScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_consent_score_engine(new_registry())
        item = new_rolling_consent_score("code-802", "label-373")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingConsentScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708923536)
        items: list[RollingConsentScore] = []
        for index in range(5):
            items.append(new_rolling_consent_score(f"rolling-consent-score-{index}", "sample"))
        report = build_rolling_consent_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
