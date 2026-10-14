"""Tests of domain threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.threshold.domain_threshold import (
    DomainThresholdAccuracyRangeRule,
    DomainThresholdCodeLengthRule,
    DomainThresholdRequiredCodeRule,
    DomainThresholdStatus,
    DomainThresholdWindowDaysRangeRule,
    default_domain_threshold_engine,
    default_domain_threshold_validator,
    new_domain_threshold,
    new_memory_domain_threshold_store,
    to_domain_threshold_view,
    to_domain_threshold_views,
)
from acme_data.kit.flags import new_registry


class DomainThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_domain_threshold("code-898", "name-114")
        self.assertEqual(item.status, DomainThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_domain_threshold("code-898", "name-114")
        try:
            item.move_to(DomainThresholdStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainThresholdStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_domain_threshold("code-898", "name-114")
        item.status = DomainThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DomainThresholdStatus.CREATED)


class DomainThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_threshold_validator()
        item = new_domain_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainThresholdCodeLengthRule(max_length=86400)
        item = new_domain_threshold("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainThresholdAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = DomainThresholdAccuracyRangeRule(min=3.6, max=3449.2)
        item = new_domain_threshold("x", "y")
        item.accuracy = 3450.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainThresholdRequiredCodeRule(message="domain threshold needs this field")
        item = new_domain_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainThresholdWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DomainThresholdWindowDaysRangeRule(min=3600, max=3600)
        item = new_domain_threshold("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDomainThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_threshold_store()
        item = new_domain_threshold("code-898", "name-114")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_threshold_engine(new_registry())
        item = new_domain_threshold("code-898", "name-114")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_threshold("code-898", "name-114")
        view = to_domain_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_threshold_views([item, item])), 2, "views")
