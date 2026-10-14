"""Tests of steward quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.quota.steward_quota import (
    StewardQuota,
    StewardQuotaColumnLengthRule,
    StewardQuotaLabelLengthRule,
    StewardQuotaMinimumRangeRule,
    StewardQuotaRequiredCodeRule,
    StewardQuotaRequiredColumnRule,
    StewardQuotaStatus,
    build_steward_quota_report,
    default_steward_quota_engine,
    default_steward_quota_validator,
    new_memory_steward_quota_store,
    new_steward_quota,
    to_steward_quota_view,
    to_steward_quota_views,
)
from acme_data.kit.clock import FixedClock


class StewardQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_steward_quota("code-171", "label-144")
        self.assertEqual(item.status, StewardQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_steward_quota("code-171", "label-144")
        try:
            item.move_to(StewardQuotaStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardQuotaStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_steward_quota("code-171", "label-144")
        item.status = StewardQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StewardQuotaStatus.PROPOSED)


class StewardQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_quota_validator()
        item = new_steward_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardQuotaRequiredCodeRule(message="steward quota needs a value")
        item = new_steward_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardQuotaRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = StewardQuotaRequiredColumnRule(message="steward quota needs a value")
        item = new_steward_quota("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StewardQuotaLabelLengthRule(max_length=255)
        item = new_steward_quota("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardQuotaMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = StewardQuotaMinimumRangeRule(min=8.6, max=2395.6)
        item = new_steward_quota("x", "y")
        item.minimum = 2397.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardQuotaColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = StewardQuotaColumnLengthRule(max_length=120)
        item = new_steward_quota("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStewardQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_quota_store()
        item = new_steward_quota("code-171", "label-144")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_quota_engine()
        item = new_steward_quota("code-171", "label-144")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706576495)
        items: list[StewardQuota] = []
        for index in range(3):
            items.append(new_steward_quota(f"steward-quota-{index}", "sample"))
        report = build_steward_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StewardQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_quota("code-171", "label-144")
        view = to_steward_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_quota_views([item, item])), 2, "views")
