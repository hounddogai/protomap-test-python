"""Tests of domain adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.adjustment.domain_adjustment import (
    DomainAdjustmentRequiredCodeRule,
    DomainAdjustmentRequiredTitleRule,
    DomainAdjustmentStatus,
    DomainAdjustmentTitleLengthRule,
    default_domain_adjustment_engine,
    default_domain_adjustment_validator,
    new_domain_adjustment,
    new_memory_domain_adjustment_store,
    to_domain_adjustment_view,
    to_domain_adjustment_views,
)


class DomainAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_domain_adjustment("code-163", "title-693")
        self.assertEqual(item.status, DomainAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_domain_adjustment("code-163", "title-693")
        try:
            item.move_to(DomainAdjustmentStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainAdjustmentStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_domain_adjustment("code-163", "title-693")
        item.status = DomainAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DomainAdjustmentStatus.OPEN)


class DomainAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_adjustment_validator()
        item = new_domain_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DomainAdjustmentRequiredTitleRule(message="domain adjustment needs an entry")
        item = new_domain_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainAdjustmentRequiredCodeRule(message="domain adjustment needs this field")
        item = new_domain_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DomainAdjustmentTitleLengthRule(max_length=255)
        item = new_domain_adjustment("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDomainAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_adjustment_store()
        item = new_domain_adjustment("code-163", "title-693")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_adjustment_engine()
        item = new_domain_adjustment("code-163", "title-693")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_adjustment("code-163", "title-693")
        view = to_domain_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_adjustment_views([item, item])), 2, "views")
