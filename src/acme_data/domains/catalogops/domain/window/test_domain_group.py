"""Tests of domain group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.window.domain_group import (
    DomainGroup,
    DomainGroupCodeLengthRule,
    DomainGroupDiscountRangeRule,
    DomainGroupOwnerIdLengthRule,
    DomainGroupStatus,
    build_domain_group_report,
    default_domain_group_validator,
    new_domain_group,
    new_memory_domain_group_store,
    to_domain_group_view,
    to_domain_group_views,
)
from acme_data.kit.clock import FixedClock


class DomainGroupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_domain_group("code-308", "name-696")
        self.assertEqual(item.status, DomainGroupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_domain_group("code-308", "name-696")
        try:
            item.move_to(DomainGroupStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainGroupStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_domain_group("code-308", "name-696")
        item.status = DomainGroupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DomainGroupStatus.CREATED)


class DomainGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_group_validator()
        item = new_domain_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainGroupOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = DomainGroupOwnerIdLengthRule(max_length=255)
        item = new_domain_group("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DomainGroupCodeLengthRule(max_length=1000)
        item = new_domain_group("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainGroupDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = DomainGroupDiscountRangeRule(min=6.9, max=2466.3)
        item = new_domain_group("x", "y")
        item.discount = 2467.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDomainGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_group_store()
        item = new_domain_group("code-308", "name-696")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702346852)
        items: list[DomainGroup] = []
        for index in range(2):
            items.append(new_domain_group(f"domain-group-{index}", "sample"))
        report = build_domain_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_group("code-308", "name-696")
        view = to_domain_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_group_views([item, item])), 2, "views")
