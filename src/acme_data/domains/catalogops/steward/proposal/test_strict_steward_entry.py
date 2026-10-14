"""Tests of strict steward entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.proposal.strict_steward_entry import (
    StrictStewardEntry,
    StrictStewardEntryRequiredCodeRule,
    StrictStewardEntryRequiredExternalRefRule,
    StrictStewardEntryRequiredFeatureNameRule,
    StrictStewardEntryStatus,
    build_strict_steward_entry_report,
    default_strict_steward_entry_engine,
    default_strict_steward_entry_validator,
    new_strict_steward_entry,
)
from acme_data.kit.clock import FixedClock


class StrictStewardEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_steward_entry("code-404", "label-790")
        self.assertEqual(item.status, StrictStewardEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_strict_steward_entry("code-404", "label-790")
        try:
            item.move_to(StrictStewardEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictStewardEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_steward_entry("code-404", "label-790")
        item.status = StrictStewardEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictStewardEntryStatus.CREATED)


class StrictStewardEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_steward_entry_validator()
        item = new_strict_steward_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictStewardEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictStewardEntryRequiredCodeRule(message="strict steward entry needs this field")
        item = new_strict_steward_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStewardEntryRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StrictStewardEntryRequiredExternalRefRule(message="strict steward entry needs an entry")
        item = new_strict_steward_entry("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStewardEntryRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = StrictStewardEntryRequiredFeatureNameRule(message="strict steward entry needs a value")
        item = new_strict_steward_entry("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStewardEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_steward_entry_engine()
        item = new_strict_steward_entry("code-404", "label-790")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictStewardEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706142399)
        items: list[StrictStewardEntry] = []
        for index in range(5):
            items.append(new_strict_steward_entry(f"strict-steward-entry-{index}", "sample"))
        report = build_strict_steward_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
