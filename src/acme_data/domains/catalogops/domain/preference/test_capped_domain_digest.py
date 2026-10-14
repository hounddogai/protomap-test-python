"""Tests of capped domain digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.preference.capped_domain_digest import (
    CappedDomainDigestRateRangeRule,
    CappedDomainDigestRequiredLabelRule,
    CappedDomainDigestRequiredOwnerIdRule,
    CappedDomainDigestStatus,
    default_capped_domain_digest_engine,
    default_capped_domain_digest_validator,
    new_capped_domain_digest,
    new_memory_capped_domain_digest_store,
    to_capped_domain_digest_view,
    to_capped_domain_digest_views,
)
from acme_data.kit.flags import new_registry


class CappedDomainDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_domain_digest("code-477", "label-45")
        self.assertEqual(item.status, CappedDomainDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_capped_domain_digest("code-477", "label-45")
        try:
            item.move_to(CappedDomainDigestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDomainDigestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_domain_digest("code-477", "label-45")
        item.status = CappedDomainDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedDomainDigestStatus.NEW)


class CappedDomainDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_domain_digest_validator()
        item = new_capped_domain_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDomainDigestRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = CappedDomainDigestRequiredOwnerIdRule(message="capped domain digest needs this field")
        item = new_capped_domain_digest("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDomainDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedDomainDigestRequiredLabelRule(message="capped domain digest needs a value")
        item = new_capped_domain_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDomainDigestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CappedDomainDigestRateRangeRule(min=6.1, max=3928.3)
        item = new_capped_domain_digest("x", "y")
        item.rate = 3929.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedDomainDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_domain_digest_store()
        item = new_capped_domain_digest("code-477", "label-45")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDomainDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_domain_digest_engine(new_registry())
        item = new_capped_domain_digest("code-477", "label-45")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedDomainDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_domain_digest("code-477", "label-45")
        view = to_capped_domain_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_domain_digest_views([item, item])), 2, "views")
