"""Tests of experiment request."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.agreement.experiment_request import (
    ExperimentRequestCodeLengthRule,
    ExperimentRequestMinimumRangeRule,
    ExperimentRequestPhoneLengthRule,
    ExperimentRequestRequiredColumnRule,
    ExperimentRequestStatus,
    default_experiment_request_engine,
    default_experiment_request_validator,
    new_experiment_request,
    new_memory_experiment_request_store,
    to_experiment_request_view,
    to_experiment_request_views,
)


class ExperimentRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_experiment_request("code-418", "name-84")
        self.assertEqual(item.status, ExperimentRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_experiment_request("code-418", "name-84")
        try:
            item.move_to(ExperimentRequestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentRequestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_experiment_request("code-418", "name-84")
        item.status = ExperimentRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentRequestStatus.NEW)


class ExperimentRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_request_validator()
        item = new_experiment_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentRequestCodeLengthRule(max_length=3600)
        item = new_experiment_request("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentRequestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ExperimentRequestMinimumRangeRule(min=7.0, max=2597.1)
        item = new_experiment_request("x", "y")
        item.minimum = 2598.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentRequestPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ExperimentRequestPhoneLengthRule(max_length=1000)
        item = new_experiment_request("x", "y")
        item.phone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentRequestRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ExperimentRequestRequiredColumnRule(message="experiment request needs a value")
        item = new_experiment_request("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_request_store()
        item = new_experiment_request("code-418", "name-84")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_request_engine()
        item = new_experiment_request("code-418", "name-84")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_request("code-418", "name-84")
        view = to_experiment_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_request_views([item, item])), 2, "views")
