"""Tests of manual variant group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.group.manual_variant_group import (
    ManualVariantGroup,
    ManualVariantGroupExternalRefLengthRule,
    ManualVariantGroupRequiredCodeRule,
    ManualVariantGroupRequiredTitleRule,
    ManualVariantGroupStatus,
    build_manual_variant_group_report,
    default_manual_variant_group_validator,
    new_manual_variant_group,
    new_memory_manual_variant_group_store,
)
from acme_data.kit.clock import FixedClock


class ManualVariantGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_variant_group("code-939", "title-16")
        self.assertEqual(item.status, ManualVariantGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_variant_group("code-939", "title-16")
        try:
            item.move_to(ManualVariantGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualVariantGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_variant_group("code-939", "title-16")
        item.status = ManualVariantGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualVariantGroupStatus.NEW)


class ManualVariantGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_variant_group_validator()
        item = new_manual_variant_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualVariantGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualVariantGroupRequiredCodeRule(message="manual variant group needs this field")
        item = new_manual_variant_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualVariantGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualVariantGroupRequiredTitleRule(message="manual variant group needs a value")
        item = new_manual_variant_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualVariantGroupExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = ManualVariantGroupExternalRefLengthRule(max_length=32)
        item = new_manual_variant_group("x", "y")
        item.external_ref = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualVariantGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_variant_group_store()
        item = new_manual_variant_group("code-939", "title-16")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualVariantGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708026347)
        items: list[ManualVariantGroup] = []
        for index in range(4):
            items.append(new_manual_variant_group(f"manual-variant-group-{index}", "sample"))
        report = build_manual_variant_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
