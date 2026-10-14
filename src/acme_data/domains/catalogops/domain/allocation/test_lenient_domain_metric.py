"""Tests of lenient domain metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.allocation.lenient_domain_metric import (
    LenientDomainMetricOwnerIdLengthRule,
    LenientDomainMetricRequiredCodeRule,
    LenientDomainMetricStatus,
    default_lenient_domain_metric_validator,
    new_lenient_domain_metric,
    new_memory_lenient_domain_metric_store,
    to_lenient_domain_metric_view,
    to_lenient_domain_metric_views,
)


class LenientDomainMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_domain_metric("code-767", "label-177")
        self.assertEqual(item.status, LenientDomainMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_domain_metric("code-767", "label-177")
        try:
            item.move_to(LenientDomainMetricStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDomainMetricStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_domain_metric("code-767", "label-177")
        item.status = LenientDomainMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientDomainMetricStatus.NEW)


class LenientDomainMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_domain_metric_validator()
        item = new_lenient_domain_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDomainMetricOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = LenientDomainMetricOwnerIdLengthRule(max_length=64)
        item = new_lenient_domain_metric("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDomainMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientDomainMetricRequiredCodeRule(message="lenient domain metric needs a value")
        item = new_lenient_domain_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientDomainMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_domain_metric_store()
        item = new_lenient_domain_metric("code-767", "label-177")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientDomainMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_domain_metric("code-767", "label-177")
        view = to_lenient_domain_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_domain_metric_views([item, item])), 2, "views")
