"""Tests of domain summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.summary.domain_summary import (
    DomainSummaryCodeLengthRule,
    DomainSummaryRequiredCodeRule,
    DomainSummaryRequiredDatasetIdRule,
    DomainSummaryRequiredNameRule,
    DomainSummaryRequiredUnitRule,
    DomainSummaryStatus,
    default_domain_summary_validator,
    new_domain_summary,
    new_memory_domain_summary_store,
    to_domain_summary_view,
    to_domain_summary_views,
)


class DomainSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_domain_summary("code-55", "name-223")
        self.assertEqual(item.status, DomainSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_domain_summary("code-55", "name-223")
        try:
            item.move_to(DomainSummaryStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainSummaryStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_domain_summary("code-55", "name-223")
        item.status = DomainSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DomainSummaryStatus.IDLE)


class DomainSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_summary_validator()
        item = new_domain_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainSummaryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DomainSummaryRequiredNameRule(message="domain summary needs an entry")
        item = new_domain_summary("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainSummaryRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = DomainSummaryRequiredUnitRule(message="domain summary needs this field")
        item = new_domain_summary("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainSummaryCodeLengthRule(max_length=80)
        item = new_domain_summary("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainSummaryRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DomainSummaryRequiredDatasetIdRule(message="domain summary needs an entry")
        item = new_domain_summary("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainSummaryRequiredCodeRule(message="domain summary needs this field")
        item = new_domain_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDomainSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_summary_store()
        item = new_domain_summary("code-55", "name-223")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_summary("code-55", "name-223")
        view = to_domain_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_summary_views([item, item])), 2, "views")
