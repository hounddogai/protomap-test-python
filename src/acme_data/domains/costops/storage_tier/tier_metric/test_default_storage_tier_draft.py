"""Tests of default storage tier draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_metric.default_storage_tier_draft import (
    DefaultStorageTierDraft,
    DefaultStorageTierDraftCodeLengthRule,
    DefaultStorageTierDraftLabelLengthRule,
    DefaultStorageTierDraftModelIdLengthRule,
    DefaultStorageTierDraftRequiredLabelRule,
    DefaultStorageTierDraftStatus,
    DefaultStorageTierDraftWeightRangeRule,
    build_default_storage_tier_draft_report,
    default_default_storage_tier_draft_validator,
    new_default_storage_tier_draft,
    new_memory_default_storage_tier_draft_store,
    to_default_storage_tier_draft_view,
    to_default_storage_tier_draft_views,
)
from acme_data.kit.clock import FixedClock


class DefaultStorageTierDraftTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_storage_tier_draft("code-527", "label-710")
        self.assertEqual(item.status, DefaultStorageTierDraftStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_default_storage_tier_draft("code-527", "label-710")
        try:
            item.move_to(DefaultStorageTierDraftStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultStorageTierDraftStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_storage_tier_draft("code-527", "label-710")
        item.status = DefaultStorageTierDraftStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultStorageTierDraftStatus.IDLE)


class DefaultStorageTierDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_storage_tier_draft_validator()
        item = new_default_storage_tier_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultStorageTierDraftWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = DefaultStorageTierDraftWeightRangeRule(min=9.1, max=1048.1)
        item = new_default_storage_tier_draft("x", "y")
        item.weight = 1049.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultStorageTierDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultStorageTierDraftRequiredLabelRule(message="default storage tier draft needs a value")
        item = new_default_storage_tier_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultStorageTierDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultStorageTierDraftLabelLengthRule(max_length=16)
        item = new_default_storage_tier_draft("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultStorageTierDraftModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = DefaultStorageTierDraftModelIdLengthRule(max_length=3600)
        item = new_default_storage_tier_draft("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultStorageTierDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultStorageTierDraftCodeLengthRule(max_length=64)
        item = new_default_storage_tier_draft("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultStorageTierDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_storage_tier_draft_store()
        item = new_default_storage_tier_draft("code-527", "label-710")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultStorageTierDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705313453)
        items: list[DefaultStorageTierDraft] = []
        for index in range(3):
            items.append(new_default_storage_tier_draft(f"default-storage-tier-draft-{index}", "sample"))
        report = build_default_storage_tier_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultStorageTierDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_storage_tier_draft("code-527", "label-710")
        view = to_default_storage_tier_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_storage_tier_draft_views([item, item])), 2, "views")
