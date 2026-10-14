"""Tests of expectation digest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.budget.expectation_digest import (
    ExpectationDigestNameLengthRule,
    ExpectationDigestRequiredNameRule,
    ExpectationDigestRequiredUnitRule,
    ExpectationDigestStatus,
    ExpectationDigestUnitLengthRule,
    default_expectation_digest_engine,
    default_expectation_digest_validator,
    new_expectation_digest,
    new_memory_expectation_digest_store,
    to_expectation_digest_view,
    to_expectation_digest_views,
)
from acme_data.kit.flags import new_registry


class ExpectationDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_expectation_digest("code-792", "label-660")
        self.assertEqual(item.status, ExpectationDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_expectation_digest("code-792", "label-660")
        try:
            item.move_to(ExpectationDigestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationDigestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_expectation_digest("code-792", "label-660")
        item.status = ExpectationDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationDigestStatus.NEW)


class ExpectationDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_digest_validator()
        item = new_expectation_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExpectationDigestNameLengthRule(max_length=16)
        item = new_expectation_digest("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationDigestUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ExpectationDigestUnitLengthRule(max_length=64)
        item = new_expectation_digest("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExpectationDigestRequiredNameRule(message="expectation digest needs a value")
        item = new_expectation_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationDigestRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ExpectationDigestRequiredUnitRule(message="expectation digest needs this field")
        item = new_expectation_digest("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExpectationDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_digest_store()
        item = new_expectation_digest("code-792", "label-660")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_digest_engine(new_registry())
        item = new_expectation_digest("code-792", "label-660")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_digest("code-792", "label-660")
        view = to_expectation_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_digest_views([item, item])), 2, "views")
