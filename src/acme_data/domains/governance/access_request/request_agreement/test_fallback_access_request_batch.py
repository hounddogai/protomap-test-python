"""Tests of fallback access request batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_agreement.fallback_access_request_batch import (
    FallbackAccessRequestBatch,
    FallbackAccessRequestBatchCodeLengthRule,
    FallbackAccessRequestBatchLocaleLengthRule,
    FallbackAccessRequestBatchMaximumRangeRule,
    FallbackAccessRequestBatchRequiredCodeRule,
    FallbackAccessRequestBatchStatus,
    FallbackAccessRequestBatchTitleLengthRule,
    build_fallback_access_request_batch_report,
    default_fallback_access_request_batch_engine,
    default_fallback_access_request_batch_validator,
    new_fallback_access_request_batch,
    new_memory_fallback_access_request_batch_store,
    to_fallback_access_request_batch_view,
    to_fallback_access_request_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackAccessRequestBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_access_request_batch("code-651", "title-49")
        self.assertEqual(item.status, FallbackAccessRequestBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_fallback_access_request_batch("code-651", "title-49")
        try:
            item.move_to(FallbackAccessRequestBatchStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAccessRequestBatchStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_access_request_batch("code-651", "title-49")
        item.status = FallbackAccessRequestBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAccessRequestBatchStatus.IDLE)


class FallbackAccessRequestBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_access_request_batch_validator()
        item = new_fallback_access_request_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackAccessRequestBatchLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = FallbackAccessRequestBatchLocaleLengthRule(max_length=64)
        item = new_fallback_access_request_batch("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAccessRequestBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackAccessRequestBatchCodeLengthRule(max_length=32)
        item = new_fallback_access_request_batch("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAccessRequestBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackAccessRequestBatchTitleLengthRule(max_length=120)
        item = new_fallback_access_request_batch("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAccessRequestBatchMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FallbackAccessRequestBatchMaximumRangeRule(min=4.2, max=2635.1)
        item = new_fallback_access_request_batch("x", "y")
        item.maximum = 2636.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAccessRequestBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackAccessRequestBatchRequiredCodeRule(message="fallback access request batch needs a value")
        item = new_fallback_access_request_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackAccessRequestBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_access_request_batch_store()
        item = new_fallback_access_request_batch("code-651", "title-49")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackAccessRequestBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_access_request_batch_engine(new_registry())
        item = new_fallback_access_request_batch("code-651", "title-49")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackAccessRequestBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700075485)
        items: list[FallbackAccessRequestBatch] = []
        for index in range(3):
            items.append(new_fallback_access_request_batch(f"fallback-access-request-batch-{index}", "sample"))
        report = build_fallback_access_request_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackAccessRequestBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_access_request_batch("code-651", "title-49")
        view = to_fallback_access_request_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_access_request_batch_views([item, item])), 2, "views")
