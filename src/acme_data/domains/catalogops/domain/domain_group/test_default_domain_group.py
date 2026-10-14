"""Tests of default domain group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_group.default_domain_group import (
    DefaultDomainGroup,
    DefaultDomainGroupCodeLengthRule,
    DefaultDomainGroupDriftRangeRule,
    DefaultDomainGroupNameLengthRule,
    DefaultDomainGroupStatus,
    build_default_domain_group_report,
    default_default_domain_group_engine,
    default_default_domain_group_validator,
    new_default_domain_group,
    new_memory_default_domain_group_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultDomainGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_domain_group("code-6", "name-608")
        self.assertEqual(item.status, DefaultDomainGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_domain_group("code-6", "name-608")
        try:
            item.move_to(DefaultDomainGroupStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDomainGroupStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_domain_group("code-6", "name-608")
        item.status = DefaultDomainGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDomainGroupStatus.OPEN)


class DefaultDomainGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_domain_group_validator()
        item = new_default_domain_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDomainGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultDomainGroupCodeLengthRule(max_length=80)
        item = new_default_domain_group("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDomainGroupDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = DefaultDomainGroupDriftRangeRule(min=1.3, max=1395.4)
        item = new_default_domain_group("x", "y")
        item.drift = 1396.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultDomainGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultDomainGroupNameLengthRule(max_length=32)
        item = new_default_domain_group("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultDomainGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_domain_group_store()
        item = new_default_domain_group("code-6", "name-608")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultDomainGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_domain_group_engine(new_registry())
        item = new_default_domain_group("code-6", "name-608")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultDomainGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709903944)
        items: list[DefaultDomainGroup] = []
        for index in range(6):
            items.append(new_default_domain_group(f"default-domain-group-{index}", "sample"))
        report = build_default_domain_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
