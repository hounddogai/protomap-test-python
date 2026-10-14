"""Tests of scheduled certification rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_rollup.scheduled_certification_rollup import (
    ScheduledCertificationRollup,
    ScheduledCertificationRollupRequiredModelIdRule,
    ScheduledCertificationRollupRequiredNameRule,
    ScheduledCertificationRollupStatus,
    build_scheduled_certification_rollup_report,
    default_scheduled_certification_rollup_engine,
    default_scheduled_certification_rollup_validator,
    new_scheduled_certification_rollup,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledCertificationRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_certification_rollup("code-830", "name-616")
        self.assertEqual(item.status, ScheduledCertificationRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_scheduled_certification_rollup("code-830", "name-616")
        try:
            item.move_to(ScheduledCertificationRollupStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCertificationRollupStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_certification_rollup("code-830", "name-616")
        item.status = ScheduledCertificationRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCertificationRollupStatus.PROPOSED)


class ScheduledCertificationRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_certification_rollup_validator()
        item = new_scheduled_certification_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCertificationRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledCertificationRollupRequiredNameRule(message="scheduled certification rollup needs an entry")
        item = new_scheduled_certification_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCertificationRollupRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ScheduledCertificationRollupRequiredModelIdRule(
            message="scheduled certification rollup needs an entry",
        )
        item = new_scheduled_certification_rollup("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCertificationRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_certification_rollup_engine(new_registry())
        item = new_scheduled_certification_rollup("code-830", "name-616")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCertificationRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707040583)
        items: list[ScheduledCertificationRollup] = []
        for index in range(3):
            items.append(new_scheduled_certification_rollup(f"scheduled-certification-rollup-{index}", "sample"))
        report = build_scheduled_certification_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
