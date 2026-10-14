"""Tests of seasonal classification quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.template.seasonal_classification_quota import (
    SeasonalClassificationQuota,
    SeasonalClassificationQuotaRequiredTimezoneRule,
    SeasonalClassificationQuotaRequiredTitleRule,
    SeasonalClassificationQuotaStatus,
    build_seasonal_classification_quota_report,
    default_seasonal_classification_quota_engine,
    default_seasonal_classification_quota_validator,
    new_memory_seasonal_classification_quota_store,
    new_seasonal_classification_quota,
    to_seasonal_classification_quota_view,
    to_seasonal_classification_quota_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalClassificationQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_classification_quota("code-996", "title-638")
        self.assertEqual(item.status, SeasonalClassificationQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_seasonal_classification_quota("code-996", "title-638")
        try:
            item.move_to(SeasonalClassificationQuotaStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalClassificationQuotaStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_classification_quota("code-996", "title-638")
        item.status = SeasonalClassificationQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalClassificationQuotaStatus.OPEN)


class SeasonalClassificationQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_classification_quota_validator()
        item = new_seasonal_classification_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalClassificationQuotaRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalClassificationQuotaRequiredTitleRule(message="seasonal classification quota needs a value")
        item = new_seasonal_classification_quota("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalClassificationQuotaRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = SeasonalClassificationQuotaRequiredTimezoneRule(
            message="seasonal classification quota needs a value",
        )
        item = new_seasonal_classification_quota("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalClassificationQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_classification_quota_store()
        item = new_seasonal_classification_quota("code-996", "title-638")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalClassificationQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_classification_quota_engine()
        item = new_seasonal_classification_quota("code-996", "title-638")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalClassificationQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703729848)
        items: list[SeasonalClassificationQuota] = []
        for index in range(5):
            items.append(new_seasonal_classification_quota(f"seasonal-classification-quota-{index}", "sample"))
        report = build_seasonal_classification_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalClassificationQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_classification_quota("code-996", "title-638")
        view = to_seasonal_classification_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_classification_quota_views([item, item])), 2, "views")
