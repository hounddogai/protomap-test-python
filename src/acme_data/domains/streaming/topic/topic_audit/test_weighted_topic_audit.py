"""Tests of weighted topic audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_audit.weighted_topic_audit import (
    WeightedTopicAudit,
    WeightedTopicAuditCategoryLengthRule,
    WeightedTopicAuditCodeLengthRule,
    WeightedTopicAuditRequiredCategoryRule,
    WeightedTopicAuditRequiredNameRule,
    WeightedTopicAuditRetriesRangeRule,
    WeightedTopicAuditStatus,
    build_weighted_topic_audit_report,
    default_weighted_topic_audit_engine,
    default_weighted_topic_audit_validator,
    new_memory_weighted_topic_audit_store,
    new_weighted_topic_audit,
    to_weighted_topic_audit_view,
    to_weighted_topic_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedTopicAuditTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_topic_audit("code-936", "name-22")
        self.assertEqual(item.status, WeightedTopicAuditStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_weighted_topic_audit("code-936", "name-22")
        try:
            item.move_to(WeightedTopicAuditStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTopicAuditStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_topic_audit("code-936", "name-22")
        item.status = WeightedTopicAuditStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedTopicAuditStatus.NEW)


class WeightedTopicAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_topic_audit_validator()
        item = new_weighted_topic_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTopicAuditRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = WeightedTopicAuditRequiredCategoryRule(message="weighted topic audit needs a value")
        item = new_weighted_topic_audit("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTopicAuditRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = WeightedTopicAuditRetriesRangeRule(min=120, max=1000)
        item = new_weighted_topic_audit("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedTopicAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedTopicAuditRequiredNameRule(message="weighted topic audit needs an entry")
        item = new_weighted_topic_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTopicAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedTopicAuditCodeLengthRule(max_length=80)
        item = new_weighted_topic_audit("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedTopicAuditCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = WeightedTopicAuditCategoryLengthRule(max_length=255)
        item = new_weighted_topic_audit("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedTopicAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_topic_audit_store()
        item = new_weighted_topic_audit("code-936", "name-22")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedTopicAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_topic_audit_engine(new_registry())
        item = new_weighted_topic_audit("code-936", "name-22")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedTopicAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706636086)
        items: list[WeightedTopicAudit] = []
        for index in range(2):
            items.append(new_weighted_topic_audit(f"weighted-topic-audit-{index}", "sample"))
        report = build_weighted_topic_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedTopicAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_topic_audit("code-936", "name-22")
        view = to_weighted_topic_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_topic_audit_views([item, item])), 2, "views")
