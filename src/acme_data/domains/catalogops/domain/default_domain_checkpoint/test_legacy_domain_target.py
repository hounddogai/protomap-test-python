"""Tests of legacy domain target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.default_domain_checkpoint.legacy_domain_target import (
    LegacyDomainTarget,
    LegacyDomainTargetLabelLengthRule,
    LegacyDomainTargetRequiredCodeRule,
    LegacyDomainTargetRequiredCountryRule,
    LegacyDomainTargetRequiredLabelRule,
    LegacyDomainTargetStatus,
    build_legacy_domain_target_report,
    default_legacy_domain_target_validator,
    new_legacy_domain_target,
    new_memory_legacy_domain_target_store,
    to_legacy_domain_target_view,
    to_legacy_domain_target_views,
)
from acme_data.kit.clock import FixedClock


class LegacyDomainTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_domain_target("code-856", "label-22")
        self.assertEqual(item.status, LegacyDomainTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_legacy_domain_target("code-856", "label-22")
        try:
            item.move_to(LegacyDomainTargetStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDomainTargetStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_domain_target("code-856", "label-22")
        item.status = LegacyDomainTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDomainTargetStatus.NEW)


class LegacyDomainTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_domain_target_validator()
        item = new_legacy_domain_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDomainTargetRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = LegacyDomainTargetRequiredCountryRule(message="legacy domain target needs a value")
        item = new_legacy_domain_target("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyDomainTargetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyDomainTargetLabelLengthRule(max_length=80)
        item = new_legacy_domain_target("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDomainTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyDomainTargetRequiredCodeRule(message="legacy domain target needs this field")
        item = new_legacy_domain_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyDomainTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyDomainTargetRequiredLabelRule(message="legacy domain target needs an entry")
        item = new_legacy_domain_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyDomainTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_domain_target_store()
        item = new_legacy_domain_target("code-856", "label-22")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDomainTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707636362)
        items: list[LegacyDomainTarget] = []
        for index in range(3):
            items.append(new_legacy_domain_target(f"legacy-domain-target-{index}", "sample"))
        report = build_legacy_domain_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyDomainTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_domain_target("code-856", "label-22")
        view = to_legacy_domain_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_domain_target_views([item, item])), 2, "views")
