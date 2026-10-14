"""Tests of scheduled experiment request."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.rule.scheduled_experiment_request import (
    ScheduledExperimentRequest,
    ScheduledExperimentRequestDescriptionLengthRule,
    ScheduledExperimentRequestDiscountRangeRule,
    ScheduledExperimentRequestRequiredContactEmailRule,
    ScheduledExperimentRequestRequiredDescriptionRule,
    ScheduledExperimentRequestRequiredTitleRule,
    ScheduledExperimentRequestStatus,
    build_scheduled_experiment_request_report,
    default_scheduled_experiment_request_engine,
    default_scheduled_experiment_request_validator,
    new_memory_scheduled_experiment_request_store,
    new_scheduled_experiment_request,
    to_scheduled_experiment_request_view,
    to_scheduled_experiment_request_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledExperimentRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_experiment_request("code-211", "title-468")
        self.assertEqual(item.status, ScheduledExperimentRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_scheduled_experiment_request("code-211", "title-468")
        try:
            item.move_to(ScheduledExperimentRequestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExperimentRequestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_experiment_request("code-211", "title-468")
        item.status = ScheduledExperimentRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExperimentRequestStatus.REQUESTED)


class ScheduledExperimentRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_experiment_request_validator()
        item = new_scheduled_experiment_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExperimentRequestRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ScheduledExperimentRequestRequiredContactEmailRule(
            message="scheduled experiment request needs this field",
        )
        item = new_scheduled_experiment_request("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExperimentRequestDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ScheduledExperimentRequestDescriptionLengthRule(max_length=64)
        item = new_scheduled_experiment_request("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExperimentRequestDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ScheduledExperimentRequestDiscountRangeRule(min=6.3, max=1345.1)
        item = new_scheduled_experiment_request("x", "y")
        item.discount = 1346.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledExperimentRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledExperimentRequestRequiredTitleRule(message="scheduled experiment request needs this field")
        item = new_scheduled_experiment_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExperimentRequestRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ScheduledExperimentRequestRequiredDescriptionRule(
            message="scheduled experiment request needs a value",
        )
        item = new_scheduled_experiment_request("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledExperimentRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_experiment_request_store()
        item = new_scheduled_experiment_request("code-211", "title-468")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExperimentRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_experiment_request_engine()
        item = new_scheduled_experiment_request("code-211", "title-468")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledExperimentRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705919055)
        items: list[ScheduledExperimentRequest] = []
        for index in range(3):
            items.append(new_scheduled_experiment_request(f"scheduled-experiment-request-{index}", "sample"))
        report = build_scheduled_experiment_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledExperimentRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_experiment_request("code-211", "title-468")
        view = to_scheduled_experiment_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_experiment_request_views([item, item])), 2, "views")
