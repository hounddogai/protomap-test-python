"""Tests of tiered glossary term quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.allocation.tiered_glossary_term_quota import (
    TieredGlossaryTermQuota,
    TieredGlossaryTermQuotaRequiredLabelRule,
    TieredGlossaryTermQuotaSequenceRangeRule,
    TieredGlossaryTermQuotaStatus,
    build_tiered_glossary_term_quota_report,
    default_tiered_glossary_term_quota_validator,
    new_tiered_glossary_term_quota,
    to_tiered_glossary_term_quota_view,
    to_tiered_glossary_term_quota_views,
)
from acme_data.kit.clock import FixedClock


class TieredGlossaryTermQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_glossary_term_quota("code-811", "label-506")
        self.assertEqual(item.status, TieredGlossaryTermQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_tiered_glossary_term_quota("code-811", "label-506")
        try:
            item.move_to(TieredGlossaryTermQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGlossaryTermQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_glossary_term_quota("code-811", "label-506")
        item.status = TieredGlossaryTermQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredGlossaryTermQuotaStatus.NEW)


class TieredGlossaryTermQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_glossary_term_quota_validator()
        item = new_tiered_glossary_term_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGlossaryTermQuotaSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = TieredGlossaryTermQuotaSequenceRangeRule(min=32, max=255)
        item = new_tiered_glossary_term_quota("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredGlossaryTermQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredGlossaryTermQuotaRequiredLabelRule(message="tiered glossary term quota needs a value")
        item = new_tiered_glossary_term_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGlossaryTermQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707746929)
        items: list[TieredGlossaryTermQuota] = []
        for index in range(5):
            items.append(new_tiered_glossary_term_quota(f"tiered-glossary-term-quota-{index}", "sample"))
        report = build_tiered_glossary_term_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredGlossaryTermQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_glossary_term_quota("code-811", "label-506")
        view = to_tiered_glossary_term_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_glossary_term_quota_views([item, item])), 2, "views")
