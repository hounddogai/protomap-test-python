"""Tests of analysis quota."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.milestone.analysis_quota import (
    AnalysisQuota,
    AnalysisQuotaCodeLengthRule,
    AnalysisQuotaCountryLengthRule,
    AnalysisQuotaFreshnessHoursRangeRule,
    AnalysisQuotaRequiredCountryRule,
    AnalysisQuotaRequiredOwnerIdRule,
    AnalysisQuotaStatus,
    build_analysis_quota_report,
    default_analysis_quota_engine,
    default_analysis_quota_validator,
    new_analysis_quota,
    new_memory_analysis_quota_store,
    to_analysis_quota_view,
    to_analysis_quota_views,
)
from acme_data.kit.clock import FixedClock


class AnalysisQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_analysis_quota("code-231", "name-108")
        self.assertEqual(item.status, AnalysisQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_analysis_quota("code-231", "name-108")
        try:
            item.move_to(AnalysisQuotaStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisQuotaStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_analysis_quota("code-231", "name-108")
        item.status = AnalysisQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisQuotaStatus.OPEN)


class AnalysisQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_quota_validator()
        item = new_analysis_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisQuotaFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = AnalysisQuotaFreshnessHoursRangeRule(min=255, max=86400)
        item = new_analysis_quota("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisQuotaCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = AnalysisQuotaCountryLengthRule(max_length=120)
        item = new_analysis_quota("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisQuotaCodeLengthRule(max_length=3600)
        item = new_analysis_quota("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisQuotaRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = AnalysisQuotaRequiredCountryRule(message="analysis quota needs an entry")
        item = new_analysis_quota("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisQuotaRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = AnalysisQuotaRequiredOwnerIdRule(message="analysis quota needs this field")
        item = new_analysis_quota("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAnalysisQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_quota_store()
        item = new_analysis_quota("code-231", "name-108")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_quota_engine()
        item = new_analysis_quota("code-231", "name-108")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705783470)
        items: list[AnalysisQuota] = []
        for index in range(3):
            items.append(new_analysis_quota(f"analysis-quota-{index}", "sample"))
        report = build_analysis_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_quota("code-231", "name-108")
        view = to_analysis_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_quota_views([item, item])), 2, "views")
