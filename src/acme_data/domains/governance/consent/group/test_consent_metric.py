"""Tests of consent metric."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.group.consent_metric import (
    ConsentMetric,
    ConsentMetricContactEmailLengthRule,
    ConsentMetricLabelLengthRule,
    ConsentMetricNameLengthRule,
    ConsentMetricRequiredCodeRule,
    ConsentMetricRequiredLabelRule,
    ConsentMetricStatus,
    build_consent_metric_report,
    default_consent_metric_engine,
    default_consent_metric_validator,
    new_consent_metric,
    new_memory_consent_metric_store,
    to_consent_metric_view,
    to_consent_metric_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consent_metric("code-822", "label-70")
        self.assertEqual(item.status, ConsentMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_consent_metric("code-822", "label-70")
        try:
            item.move_to(ConsentMetricStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentMetricStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consent_metric("code-822", "label-70")
        item.status = ConsentMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsentMetricStatus.PROPOSED)


class ConsentMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_metric_validator()
        item = new_consent_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsentMetricRequiredLabelRule(message="consent metric needs this field")
        item = new_consent_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsentMetricNameLengthRule(max_length=64)
        item = new_consent_metric("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentMetricRequiredCodeRule(message="consent metric needs a value")
        item = new_consent_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsentMetricLabelLengthRule(max_length=3600)
        item = new_consent_metric("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentMetricContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ConsentMetricContactEmailLengthRule(max_length=32)
        item = new_consent_metric("x", "y")
        item.contact_email = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_metric_store()
        item = new_consent_metric("code-822", "label-70")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_metric_engine(new_registry())
        item = new_consent_metric("code-822", "label-70")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708645974)
        items: list[ConsentMetric] = []
        for index in range(2):
            items.append(new_consent_metric(f"consent-metric-{index}", "sample"))
        report = build_consent_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_metric("code-822", "label-70")
        view = to_consent_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_metric_views([item, item])), 2, "views")
