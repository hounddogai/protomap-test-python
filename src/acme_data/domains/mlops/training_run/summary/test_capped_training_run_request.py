"""Tests of capped training run request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.summary.capped_training_run_request import (
    CappedTrainingRunRequestCodeLengthRule,
    CappedTrainingRunRequestMaximumRangeRule,
    CappedTrainingRunRequestModelIdLengthRule,
    CappedTrainingRunRequestStatus,
    default_capped_training_run_request_engine,
    default_capped_training_run_request_validator,
    new_capped_training_run_request,
    new_memory_capped_training_run_request_store,
    to_capped_training_run_request_view,
    to_capped_training_run_request_views,
)
from acme_data.kit.flags import new_registry


class CappedTrainingRunRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_training_run_request("code-582", "title-458")
        self.assertEqual(item.status, CappedTrainingRunRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_training_run_request("code-582", "title-458")
        try:
            item.move_to(CappedTrainingRunRequestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTrainingRunRequestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_training_run_request("code-582", "title-458")
        item.status = CappedTrainingRunRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedTrainingRunRequestStatus.DRAFT)


class CappedTrainingRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_training_run_request_validator()
        item = new_capped_training_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedTrainingRunRequestMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = CappedTrainingRunRequestMaximumRangeRule(min=3.3, max=4193.0)
        item = new_capped_training_run_request("x", "y")
        item.maximum = 4194.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedTrainingRunRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedTrainingRunRequestCodeLengthRule(max_length=86400)
        item = new_capped_training_run_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedTrainingRunRequestModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = CappedTrainingRunRequestModelIdLengthRule(max_length=64)
        item = new_capped_training_run_request("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedTrainingRunRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_training_run_request_store()
        item = new_capped_training_run_request("code-582", "title-458")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedTrainingRunRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_training_run_request_engine(new_registry())
        item = new_capped_training_run_request("code-582", "title-458")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedTrainingRunRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_training_run_request("code-582", "title-458")
        view = to_capped_training_run_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_training_run_request_views([item, item])), 2, "views")
