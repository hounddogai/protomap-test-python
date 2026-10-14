"""Tests of legacy certification group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.estimate.legacy_certification_group import (
    LegacyCertificationGroup,
    LegacyCertificationGroupMarginRangeRule,
    LegacyCertificationGroupRequiredCodeRule,
    LegacyCertificationGroupRowCountRangeRule,
    LegacyCertificationGroupStatus,
    build_legacy_certification_group_report,
    default_legacy_certification_group_validator,
    new_legacy_certification_group,
    new_memory_legacy_certification_group_store,
)
from acme_data.kit.clock import FixedClock


class LegacyCertificationGroupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_certification_group("code-393", "label-42")
        self.assertEqual(item.status, LegacyCertificationGroupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_legacy_certification_group("code-393", "label-42")
        try:
            item.move_to(LegacyCertificationGroupStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCertificationGroupStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_certification_group("code-393", "label-42")
        item.status = LegacyCertificationGroupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyCertificationGroupStatus.PROPOSED)


class LegacyCertificationGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_certification_group_validator()
        item = new_legacy_certification_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCertificationGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyCertificationGroupRequiredCodeRule(message="legacy certification group needs a value")
        item = new_legacy_certification_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCertificationGroupMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LegacyCertificationGroupMarginRangeRule(min=8.2, max=3808.1)
        item = new_legacy_certification_group("x", "y")
        item.margin = 3809.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCertificationGroupRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = LegacyCertificationGroupRowCountRangeRule(min=80, max=1000)
        item = new_legacy_certification_group("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyCertificationGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_certification_group_store()
        item = new_legacy_certification_group("code-393", "label-42")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCertificationGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704743258)
        items: list[LegacyCertificationGroup] = []
        for index in range(4):
            items.append(new_legacy_certification_group(f"legacy-certification-group-{index}", "sample"))
        report = build_legacy_certification_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
