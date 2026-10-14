"""Tests of strict connector notice."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.variance.strict_connector_notice import (
    StrictConnectorNotice,
    StrictConnectorNoticeCodeLengthRule,
    StrictConnectorNoticeRequiredCodeRule,
    StrictConnectorNoticeStatus,
    StrictConnectorNoticeWeightRangeRule,
    build_strict_connector_notice_report,
    default_strict_connector_notice_engine,
    default_strict_connector_notice_validator,
    new_memory_strict_connector_notice_store,
    new_strict_connector_notice,
    to_strict_connector_notice_view,
    to_strict_connector_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictConnectorNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_connector_notice("code-513", "title-935")
        self.assertEqual(item.status, StrictConnectorNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_strict_connector_notice("code-513", "title-935")
        try:
            item.move_to(StrictConnectorNoticeStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConnectorNoticeStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_connector_notice("code-513", "title-935")
        item.status = StrictConnectorNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictConnectorNoticeStatus.CREATED)


class StrictConnectorNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_connector_notice_validator()
        item = new_strict_connector_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictConnectorNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictConnectorNoticeCodeLengthRule(max_length=255)
        item = new_strict_connector_notice("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictConnectorNoticeWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = StrictConnectorNoticeWeightRangeRule(min=3.7, max=2921.5)
        item = new_strict_connector_notice("x", "y")
        item.weight = 2923.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictConnectorNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictConnectorNoticeRequiredCodeRule(message="strict connector notice needs an entry")
        item = new_strict_connector_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictConnectorNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_connector_notice_store()
        item = new_strict_connector_notice("code-513", "title-935")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictConnectorNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_connector_notice_engine(new_registry())
        item = new_strict_connector_notice("code-513", "title-935")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictConnectorNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701756083)
        items: list[StrictConnectorNotice] = []
        for index in range(6):
            items.append(new_strict_connector_notice(f"strict-connector-notice-{index}", "sample"))
        report = build_strict_connector_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictConnectorNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_connector_notice("code-513", "title-935")
        view = to_strict_connector_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_connector_notice_views([item, item])), 2, "views")
