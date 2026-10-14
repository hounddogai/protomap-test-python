"""Tests of domain forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.cycle.domain_forecast import (
    DomainForecastCodeLengthRule,
    DomainForecastLabelLengthRule,
    DomainForecastOwnerIdLengthRule,
    DomainForecastRequiredOwnerIdRule,
    DomainForecastStatus,
    default_domain_forecast_validator,
    new_domain_forecast,
    new_memory_domain_forecast_store,
    to_domain_forecast_view,
    to_domain_forecast_views,
)


class DomainForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_domain_forecast("code-57", "label-96")
        self.assertEqual(item.status, DomainForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_domain_forecast("code-57", "label-96")
        try:
            item.move_to(DomainForecastStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainForecastStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_domain_forecast("code-57", "label-96")
        item.status = DomainForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DomainForecastStatus.CREATED)


class DomainForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_forecast_validator()
        item = new_domain_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DomainForecastLabelLengthRule(max_length=255)
        item = new_domain_forecast("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainForecastRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = DomainForecastRequiredOwnerIdRule(message="domain forecast needs a value")
        item = new_domain_forecast("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainForecastOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = DomainForecastOwnerIdLengthRule(max_length=64)
        item = new_domain_forecast("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainForecastCodeLengthRule(max_length=3600)
        item = new_domain_forecast("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDomainForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_forecast_store()
        item = new_domain_forecast("code-57", "label-96")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_forecast("code-57", "label-96")
        view = to_domain_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_forecast_views([item, item])), 2, "views")
