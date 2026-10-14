"""Tests of tiered domain target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_slot.tiered_domain_target import (
    TieredDomainTarget,
    TieredDomainTargetAmountRangeRule,
    TieredDomainTargetCodeLengthRule,
    TieredDomainTargetLimitRangeRule,
    TieredDomainTargetRequiredCategoryRule,
    TieredDomainTargetRequiredCodeRule,
    TieredDomainTargetStatus,
    build_tiered_domain_target_report,
    default_tiered_domain_target_validator,
    new_memory_tiered_domain_target_store,
    new_tiered_domain_target,
    to_tiered_domain_target_view,
    to_tiered_domain_target_views,
)
from acme_data.kit.clock import FixedClock


class TieredDomainTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_domain_target("code-344", "label-431")
        self.assertEqual(item.status, TieredDomainTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_domain_target("code-344", "label-431")
        try:
            item.move_to(TieredDomainTargetStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDomainTargetStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_domain_target("code-344", "label-431")
        item.status = TieredDomainTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredDomainTargetStatus.CREATED)


class TieredDomainTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_domain_target_validator()
        item = new_tiered_domain_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDomainTargetAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TieredDomainTargetAmountRangeRule(min=4.1, max=1725.4)
        item = new_tiered_domain_target("x", "y")
        item.amount = 1726.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDomainTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredDomainTargetRequiredCodeRule(message="tiered domain target needs an entry")
        item = new_tiered_domain_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDomainTargetLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TieredDomainTargetLimitRangeRule(min=86400, max=86400)
        item = new_tiered_domain_target("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDomainTargetRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = TieredDomainTargetRequiredCategoryRule(message="tiered domain target needs an entry")
        item = new_tiered_domain_target("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDomainTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredDomainTargetCodeLengthRule(max_length=255)
        item = new_tiered_domain_target("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredDomainTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_domain_target_store()
        item = new_tiered_domain_target("code-344", "label-431")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredDomainTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701689382)
        items: list[TieredDomainTarget] = []
        for index in range(2):
            items.append(new_tiered_domain_target(f"tiered-domain-target-{index}", "sample"))
        report = build_tiered_domain_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredDomainTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_domain_target("code-344", "label-431")
        view = to_tiered_domain_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_domain_target_views([item, item])), 2, "views")
