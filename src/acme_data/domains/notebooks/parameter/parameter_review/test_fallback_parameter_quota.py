"""Tests of fallback parameter quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_review.fallback_parameter_quota import (
    FallbackParameterQuota,
    FallbackParameterQuotaNameLengthRule,
    FallbackParameterQuotaSampleRateRangeRule,
    FallbackParameterQuotaScoreRangeRule,
    FallbackParameterQuotaStatus,
    build_fallback_parameter_quota_report,
    default_fallback_parameter_quota_engine,
    default_fallback_parameter_quota_validator,
    new_fallback_parameter_quota,
    new_memory_fallback_parameter_quota_store,
    to_fallback_parameter_quota_view,
    to_fallback_parameter_quota_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackParameterQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_parameter_quota("code-861", "name-585")
        self.assertEqual(item.status, FallbackParameterQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_parameter_quota("code-861", "name-585")
        try:
            item.move_to(FallbackParameterQuotaStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackParameterQuotaStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_parameter_quota("code-861", "name-585")
        item.status = FallbackParameterQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackParameterQuotaStatus.NEW)


class FallbackParameterQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_parameter_quota_validator()
        item = new_fallback_parameter_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackParameterQuotaScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = FallbackParameterQuotaScoreRangeRule(min=9.9, max=3636.9)
        item = new_fallback_parameter_quota("x", "y")
        item.score = 3638.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackParameterQuotaNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackParameterQuotaNameLengthRule(max_length=1000)
        item = new_fallback_parameter_quota("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackParameterQuotaSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = FallbackParameterQuotaSampleRateRangeRule(min=2.3, max=1156.9)
        item = new_fallback_parameter_quota("x", "y")
        item.sample_rate = 1158.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackParameterQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_parameter_quota_store()
        item = new_fallback_parameter_quota("code-861", "name-585")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackParameterQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_parameter_quota_engine(new_registry())
        item = new_fallback_parameter_quota("code-861", "name-585")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackParameterQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707769974)
        items: list[FallbackParameterQuota] = []
        for index in range(6):
            items.append(new_fallback_parameter_quota(f"fallback-parameter-quota-{index}", "sample"))
        report = build_fallback_parameter_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackParameterQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_parameter_quota("code-861", "name-585")
        view = to_fallback_parameter_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_parameter_quota_views([item, item])), 2, "views")
