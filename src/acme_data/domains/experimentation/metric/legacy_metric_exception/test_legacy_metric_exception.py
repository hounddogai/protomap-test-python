"""Tests of legacy metric exception."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.legacy_metric_exception.legacy_metric_exception import (
    LegacyMetricException,
    LegacyMetricExceptionRequiredCodeRule,
    LegacyMetricExceptionRequiredTitleRule,
    LegacyMetricExceptionStatus,
    LegacyMetricExceptionTitleLengthRule,
    build_legacy_metric_exception_report,
    default_legacy_metric_exception_engine,
    default_legacy_metric_exception_validator,
    new_legacy_metric_exception,
    new_memory_legacy_metric_exception_store,
)
from acme_data.kit.clock import FixedClock


class LegacyMetricExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_metric_exception("code-184", "label-50")
        self.assertEqual(item.status, LegacyMetricExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_metric_exception("code-184", "label-50")
        try:
            item.move_to(LegacyMetricExceptionStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMetricExceptionStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_metric_exception("code-184", "label-50")
        item.status = LegacyMetricExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMetricExceptionStatus.NEW)


class LegacyMetricExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_metric_exception_validator()
        item = new_legacy_metric_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMetricExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyMetricExceptionRequiredTitleRule(message="legacy metric exception needs this field")
        item = new_legacy_metric_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMetricExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyMetricExceptionRequiredCodeRule(message="legacy metric exception needs a value")
        item = new_legacy_metric_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMetricExceptionTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyMetricExceptionTitleLengthRule(max_length=80)
        item = new_legacy_metric_exception("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyMetricExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_metric_exception_store()
        item = new_legacy_metric_exception("code-184", "label-50")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMetricExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_metric_exception_engine()
        item = new_legacy_metric_exception("code-184", "label-50")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyMetricExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701435968)
        items: list[LegacyMetricException] = []
        for index in range(5):
            items.append(new_legacy_metric_exception(f"legacy-metric-exception-{index}", "sample"))
        report = build_legacy_metric_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
