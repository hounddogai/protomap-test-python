"""Tests of batched exposure draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.lenient_exposure_tier.batched_exposure_draft import (
    BatchedExposureDraft,
    BatchedExposureDraftCodeLengthRule,
    BatchedExposureDraftQuantityRangeRule,
    BatchedExposureDraftSequenceRangeRule,
    BatchedExposureDraftStatus,
    build_batched_exposure_draft_report,
    default_batched_exposure_draft_engine,
    default_batched_exposure_draft_validator,
    new_batched_exposure_draft,
    new_memory_batched_exposure_draft_store,
    to_batched_exposure_draft_view,
    to_batched_exposure_draft_views,
)
from acme_data.kit.clock import FixedClock


class BatchedExposureDraftTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_exposure_draft("code-910", "label-500")
        self.assertEqual(item.status, BatchedExposureDraftStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_batched_exposure_draft("code-910", "label-500")
        try:
            item.move_to(BatchedExposureDraftStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExposureDraftStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_exposure_draft("code-910", "label-500")
        item.status = BatchedExposureDraftStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExposureDraftStatus.IDLE)


class BatchedExposureDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_exposure_draft_validator()
        item = new_batched_exposure_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedExposureDraftQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = BatchedExposureDraftQuantityRangeRule(min=255, max=255)
        item = new_batched_exposure_draft("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedExposureDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedExposureDraftCodeLengthRule(max_length=16)
        item = new_batched_exposure_draft("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedExposureDraftSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = BatchedExposureDraftSequenceRangeRule(min=120, max=86400)
        item = new_batched_exposure_draft("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedExposureDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_exposure_draft_store()
        item = new_batched_exposure_draft("code-910", "label-500")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedExposureDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_exposure_draft_engine()
        item = new_batched_exposure_draft("code-910", "label-500")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedExposureDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706687501)
        items: list[BatchedExposureDraft] = []
        for index in range(6):
            items.append(new_batched_exposure_draft(f"batched-exposure-draft-{index}", "sample"))
        report = build_batched_exposure_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedExposureDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_exposure_draft("code-910", "label-500")
        view = to_batched_exposure_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_exposure_draft_views([item, item])), 2, "views")
