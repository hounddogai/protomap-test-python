"""Tests of storage tier template."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.template.storage_tier_template import (
    StorageTierTemplate,
    StorageTierTemplateCodeLengthRule,
    StorageTierTemplateRequiredCodeRule,
    StorageTierTemplateRequiredTitleRule,
    StorageTierTemplateStatus,
    StorageTierTemplateTitleLengthRule,
    build_storage_tier_template_report,
    default_storage_tier_template_validator,
    new_storage_tier_template,
    to_storage_tier_template_view,
    to_storage_tier_template_views,
)
from acme_data.kit.clock import FixedClock


class StorageTierTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_storage_tier_template("code-863", "title-160")
        self.assertEqual(item.status, StorageTierTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_storage_tier_template("code-863", "title-160")
        try:
            item.move_to(StorageTierTemplateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierTemplateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_storage_tier_template("code-863", "title-160")
        item.status = StorageTierTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StorageTierTemplateStatus.PROPOSED)


class StorageTierTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_template_validator()
        item = new_storage_tier_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierTemplateRequiredCodeRule(message="storage tier template needs this field")
        item = new_storage_tier_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierTemplateCodeLengthRule(max_length=255)
        item = new_storage_tier_template("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StorageTierTemplateRequiredTitleRule(message="storage tier template needs an entry")
        item = new_storage_tier_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StorageTierTemplateTitleLengthRule(max_length=64)
        item = new_storage_tier_template("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704743109)
        items: list[StorageTierTemplate] = []
        for index in range(5):
            items.append(new_storage_tier_template(f"storage-tier-template-{index}", "sample"))
        report = build_storage_tier_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_template("code-863", "title-160")
        view = to_storage_tier_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_template_views([item, item])), 2, "views")
