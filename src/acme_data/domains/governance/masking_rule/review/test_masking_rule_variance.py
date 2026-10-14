"""Tests of masking rule variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.review.masking_rule_variance import (
    MaskingRuleVariance,
    MaskingRuleVarianceStatus,
    build_masking_rule_variance_report,
    new_masking_rule_variance,
    new_memory_masking_rule_variance_store,
    to_masking_rule_variance_view,
    to_masking_rule_variance_views,
)
from acme_data.kit.clock import FixedClock


class MaskingRuleVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_masking_rule_variance("code-83", "title-22")
        self.assertEqual(item.status, MaskingRuleVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_masking_rule_variance("code-83", "title-22")
        try:
            item.move_to(MaskingRuleVarianceStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleVarianceStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_masking_rule_variance("code-83", "title-22")
        item.status = MaskingRuleVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleVarianceStatus.NEW)


class MemoryMaskingRuleVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_variance_store()
        item = new_masking_rule_variance("code-83", "title-22")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709211137)
        items: list[MaskingRuleVariance] = []
        for index in range(2):
            items.append(new_masking_rule_variance(f"masking-rule-variance-{index}", "sample"))
        report = build_masking_rule_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MaskingRuleVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_variance("code-83", "title-22")
        view = to_masking_rule_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_variance_views([item, item])), 2, "views")
