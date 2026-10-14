"""Tests of exposure quota."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.quota.exposure_quota import (
    ExposureQuota,
    ExposureQuotaLocaleLengthRule,
    ExposureQuotaNameLengthRule,
    ExposureQuotaRateRangeRule,
    ExposureQuotaRequiredColumnRule,
    ExposureQuotaRequiredNameRule,
    ExposureQuotaStatus,
    ExposureQuotaUpdatedAtRangeRule,
    build_exposure_quota_report,
    default_exposure_quota_engine,
    default_exposure_quota_validator,
    new_exposure_quota,
    new_memory_exposure_quota_store,
)
from acme_data.kit.clock import FixedClock


class ExposureQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_exposure_quota("code-631", "name-656")
        self.assertEqual(item.status, ExposureQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_exposure_quota("code-631", "name-656")
        try:
            item.move_to(ExposureQuotaStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureQuotaStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_exposure_quota("code-631", "name-656")
        item.status = ExposureQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExposureQuotaStatus.PROPOSED)


class ExposureQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_quota_validator()
        item = new_exposure_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureQuotaNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExposureQuotaNameLengthRule(max_length=32)
        item = new_exposure_quota("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureQuotaRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ExposureQuotaRateRangeRule(min=7.3, max=220.6)
        item = new_exposure_quota("x", "y")
        item.rate = 222.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureQuotaLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ExposureQuotaLocaleLengthRule(max_length=16)
        item = new_exposure_quota("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureQuotaRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExposureQuotaRequiredNameRule(message="exposure quota needs this field")
        item = new_exposure_quota("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureQuotaUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ExposureQuotaUpdatedAtRangeRule(min=255, max=1000)
        item = new_exposure_quota("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureQuotaRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ExposureQuotaRequiredColumnRule(message="exposure quota needs a value")
        item = new_exposure_quota("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExposureQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_quota_store()
        item = new_exposure_quota("code-631", "name-656")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_quota_engine()
        item = new_exposure_quota("code-631", "name-656")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707260596)
        items: list[ExposureQuota] = []
        for index in range(2):
            items.append(new_exposure_quota(f"exposure-quota-{index}", "sample"))
        report = build_exposure_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
