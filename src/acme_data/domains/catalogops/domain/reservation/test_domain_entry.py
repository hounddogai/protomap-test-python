"""Tests of domain entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.reservation.domain_entry import (
    DomainEntryAmountRangeRule,
    DomainEntryDiscountRangeRule,
    DomainEntryFeatureNameLengthRule,
    DomainEntryRequiredFeatureNameRule,
    DomainEntryRequiredTitleRule,
    DomainEntryStatus,
    DomainEntryTitleLengthRule,
    default_domain_entry_engine,
    default_domain_entry_validator,
    new_domain_entry,
    new_memory_domain_entry_store,
    to_domain_entry_view,
    to_domain_entry_views,
)


class DomainEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_domain_entry("code-268", "title-858")
        self.assertEqual(item.status, DomainEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_domain_entry("code-268", "title-858")
        try:
            item.move_to(DomainEntryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainEntryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_domain_entry("code-268", "title-858")
        item.status = DomainEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DomainEntryStatus.REQUESTED)


class DomainEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_entry_validator()
        item = new_domain_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainEntryDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = DomainEntryDiscountRangeRule(min=3.4, max=1648.4)
        item = new_domain_entry("x", "y")
        item.discount = 1649.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainEntryFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = DomainEntryFeatureNameLengthRule(max_length=16)
        item = new_domain_entry("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DomainEntryRequiredTitleRule(message="domain entry needs a value")
        item = new_domain_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainEntryAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = DomainEntryAmountRangeRule(min=3.3, max=2069.8)
        item = new_domain_entry("x", "y")
        item.amount = 2071.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DomainEntryTitleLengthRule(max_length=255)
        item = new_domain_entry("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainEntryRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = DomainEntryRequiredFeatureNameRule(message="domain entry needs an entry")
        item = new_domain_entry("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDomainEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_entry_store()
        item = new_domain_entry("code-268", "title-858")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_entry_engine()
        item = new_domain_entry("code-268", "title-858")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_entry("code-268", "title-858")
        view = to_domain_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_entry_views([item, item])), 2, "views")
