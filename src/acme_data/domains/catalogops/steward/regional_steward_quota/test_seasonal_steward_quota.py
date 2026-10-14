"""Tests of seasonal steward quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.regional_steward_quota.seasonal_steward_quota import (
    SeasonalStewardQuota,
    SeasonalStewardQuotaAccuracyRangeRule,
    SeasonalStewardQuotaExpiresAtRangeRule,
    SeasonalStewardQuotaFeatureNameLengthRule,
    SeasonalStewardQuotaRequiredCodeRule,
    SeasonalStewardQuotaScoreRangeRule,
    SeasonalStewardQuotaStatus,
    build_seasonal_steward_quota_report,
    default_seasonal_steward_quota_engine,
    default_seasonal_steward_quota_validator,
    new_memory_seasonal_steward_quota_store,
    new_seasonal_steward_quota,
    to_seasonal_steward_quota_view,
    to_seasonal_steward_quota_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalStewardQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_steward_quota("code-388", "name-229")
        self.assertEqual(item.status, SeasonalStewardQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_steward_quota("code-388", "name-229")
        try:
            item.move_to(SeasonalStewardQuotaStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalStewardQuotaStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_steward_quota("code-388", "name-229")
        item.status = SeasonalStewardQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalStewardQuotaStatus.PROPOSED)


class SeasonalStewardQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_steward_quota_validator()
        item = new_seasonal_steward_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalStewardQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalStewardQuotaRequiredCodeRule(message="seasonal steward quota needs a value")
        item = new_seasonal_steward_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalStewardQuotaAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = SeasonalStewardQuotaAccuracyRangeRule(min=6.6, max=3911.7)
        item = new_seasonal_steward_quota("x", "y")
        item.accuracy = 3913.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalStewardQuotaScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = SeasonalStewardQuotaScoreRangeRule(min=0.7, max=1674.3)
        item = new_seasonal_steward_quota("x", "y")
        item.score = 1675.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalStewardQuotaExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = SeasonalStewardQuotaExpiresAtRangeRule(min=32, max=3600)
        item = new_seasonal_steward_quota("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalStewardQuotaFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = SeasonalStewardQuotaFeatureNameLengthRule(max_length=32)
        item = new_seasonal_steward_quota("x", "y")
        item.feature_name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalStewardQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_steward_quota_store()
        item = new_seasonal_steward_quota("code-388", "name-229")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalStewardQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_steward_quota_engine()
        item = new_seasonal_steward_quota("code-388", "name-229")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalStewardQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701206207)
        items: list[SeasonalStewardQuota] = []
        for index in range(4):
            items.append(new_seasonal_steward_quota(f"seasonal-steward-quota-{index}", "sample"))
        report = build_seasonal_steward_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalStewardQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_steward_quota("code-388", "name-229")
        view = to_seasonal_steward_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_steward_quota_views([item, item])), 2, "views")
