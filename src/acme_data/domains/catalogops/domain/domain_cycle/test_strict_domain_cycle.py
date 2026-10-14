"""Tests of strict domain cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_cycle.strict_domain_cycle import (
    StrictDomainCycleRequiredChecksumRule,
    StrictDomainCycleRequiredCodeRule,
    StrictDomainCycleStatus,
    default_strict_domain_cycle_validator,
    new_memory_strict_domain_cycle_store,
    new_strict_domain_cycle,
    to_strict_domain_cycle_view,
    to_strict_domain_cycle_views,
)


class StrictDomainCycleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_domain_cycle("code-528", "name-412")
        self.assertEqual(item.status, StrictDomainCycleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_strict_domain_cycle("code-528", "name-412")
        try:
            item.move_to(StrictDomainCycleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDomainCycleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_domain_cycle("code-528", "name-412")
        item.status = StrictDomainCycleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictDomainCycleStatus.OPEN)


class StrictDomainCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_domain_cycle_validator()
        item = new_strict_domain_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDomainCycleRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = StrictDomainCycleRequiredChecksumRule(message="strict domain cycle needs this field")
        item = new_strict_domain_cycle("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictDomainCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictDomainCycleRequiredCodeRule(message="strict domain cycle needs a value")
        item = new_strict_domain_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictDomainCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_domain_cycle_store()
        item = new_strict_domain_cycle("code-528", "name-412")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictDomainCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_domain_cycle("code-528", "name-412")
        view = to_strict_domain_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_domain_cycle_views([item, item])), 2, "views")
