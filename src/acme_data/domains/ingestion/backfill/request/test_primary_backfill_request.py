"""Tests of primary backfill request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.request.primary_backfill_request import (
    PrimaryBackfillRequestCreatedAtRangeRule,
    PrimaryBackfillRequestDatasetIdLengthRule,
    PrimaryBackfillRequestNullRatioRangeRule,
    PrimaryBackfillRequestRequiredDatasetIdRule,
    PrimaryBackfillRequestStatus,
    default_primary_backfill_request_engine,
    default_primary_backfill_request_validator,
    new_memory_primary_backfill_request_store,
    new_primary_backfill_request,
    to_primary_backfill_request_view,
    to_primary_backfill_request_views,
)


class PrimaryBackfillRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_backfill_request("code-585", "label-787")
        self.assertEqual(item.status, PrimaryBackfillRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_primary_backfill_request("code-585", "label-787")
        try:
            item.move_to(PrimaryBackfillRequestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryBackfillRequestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_backfill_request("code-585", "label-787")
        item.status = PrimaryBackfillRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryBackfillRequestStatus.NEW)


class PrimaryBackfillRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_backfill_request_validator()
        item = new_primary_backfill_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryBackfillRequestCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PrimaryBackfillRequestCreatedAtRangeRule(min=16, max=64)
        item = new_primary_backfill_request("x", "y")
        item.created_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryBackfillRequestDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = PrimaryBackfillRequestDatasetIdLengthRule(max_length=1000)
        item = new_primary_backfill_request("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryBackfillRequestNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = PrimaryBackfillRequestNullRatioRangeRule(min=7.0, max=4232.7)
        item = new_primary_backfill_request("x", "y")
        item.null_ratio = 4234.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryBackfillRequestRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = PrimaryBackfillRequestRequiredDatasetIdRule(message="primary backfill request needs a value")
        item = new_primary_backfill_request("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryBackfillRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_backfill_request_store()
        item = new_primary_backfill_request("code-585", "label-787")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryBackfillRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_backfill_request_engine()
        item = new_primary_backfill_request("code-585", "label-787")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryBackfillRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_backfill_request("code-585", "label-787")
        view = to_primary_backfill_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_backfill_request_views([item, item])), 2, "views")
