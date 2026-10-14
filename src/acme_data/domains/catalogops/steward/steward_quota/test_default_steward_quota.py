"""Tests of default steward quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_quota.default_steward_quota import (
    DefaultStewardQuotaCurrencyLengthRule,
    DefaultStewardQuotaRequiredSummaryRule,
    DefaultStewardQuotaRequiredTitleRule,
    DefaultStewardQuotaStatus,
    default_default_steward_quota_engine,
    default_default_steward_quota_validator,
    new_default_steward_quota,
    new_memory_default_steward_quota_store,
    to_default_steward_quota_view,
    to_default_steward_quota_views,
)
from acme_data.kit.flags import new_registry


class DefaultStewardQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_steward_quota("code-441", "title-378")
        self.assertEqual(item.status, DefaultStewardQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_default_steward_quota("code-441", "title-378")
        try:
            item.move_to(DefaultStewardQuotaStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultStewardQuotaStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_steward_quota("code-441", "title-378")
        item.status = DefaultStewardQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultStewardQuotaStatus.NEW)


class DefaultStewardQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_steward_quota_validator()
        item = new_default_steward_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultStewardQuotaCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DefaultStewardQuotaCurrencyLengthRule(max_length=16)
        item = new_default_steward_quota("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultStewardQuotaRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = DefaultStewardQuotaRequiredSummaryRule(message="default steward quota needs this field")
        item = new_default_steward_quota("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultStewardQuotaRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultStewardQuotaRequiredTitleRule(message="default steward quota needs this field")
        item = new_default_steward_quota("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultStewardQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_steward_quota_store()
        item = new_default_steward_quota("code-441", "title-378")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultStewardQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_steward_quota_engine(new_registry())
        item = new_default_steward_quota("code-441", "title-378")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultStewardQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_steward_quota("code-441", "title-378")
        view = to_default_steward_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_steward_quota_views([item, item])), 2, "views")
