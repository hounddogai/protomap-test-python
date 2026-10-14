"""Primary schema rules: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.record_item.primary_schema_score import normalize_primary_schema_score_code
from acme_data.domains.streaming.schema.record_item.weighted_schema_draft import WeightedSchemaDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimarySchemaRuleStatus(StrEnum):
    """Where a primary schema rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimarySchemaRule:
    """A primary schema rule as the schema team keeps it."""

    code: str
    name: str
    bytes_scanned: int
    approved: bool
    attributes: dict[str, str]
    feature_name: str
    pinned: bool
    timezone: str
    status: PrimarySchemaRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySchemaRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimarySchemaRuleStatus) -> bool:
        match self.status:
            case PrimarySchemaRuleStatus.PROPOSED:
                match next_:
                    case PrimarySchemaRuleStatus.APPROVED | PrimarySchemaRuleStatus.REJECTED:
                        return True
                return False
            case PrimarySchemaRuleStatus.APPROVED:
                match next_:
                    case PrimarySchemaRuleStatus.WITHDRAWN:
                        return True
                return False
            case PrimarySchemaRuleStatus.REJECTED:
                match next_:
                    case PrimarySchemaRuleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimarySchemaRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary schema rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> PrimarySchemaRule:
        return PrimarySchemaRule(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            approved=self.approved,
            attributes=self.attributes,
            feature_name=self.feature_name,
            pinned=self.pinned,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_schema_rule(code: str, name: str) -> PrimarySchemaRule:
    """Starts a primary schema rule in status proposed."""
    return PrimarySchemaRule(
        code=code,
        name=name,
        bytes_scanned=0,
        approved=False,
        attributes={},
        feature_name="",
        pinned=False,
        timezone="",
        status=PrimarySchemaRuleStatus.PROPOSED,
    )


class PrimarySchemaRuleRule(Protocol):
    """A rule a primary schema rule must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySchemaRule) -> list[str]: ...


@dataclass
class PrimarySchemaRuleCodePrefixRule:
    prefix: str

    def check(self, item: PrimarySchemaRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimarySchemaRuleRequiredTimezoneRule:
    message: str

    def check(self, item: PrimarySchemaRule) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySchemaRuleApprovedGuardRule:
    limit: int

    def check(self, item: PrimarySchemaRule) -> list[str]:
        if item.approved and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimarySchemaRuleValidator:
    """Runs every rule of a primary schema rule."""

    rules: list[PrimarySchemaRuleRule]

    def validate(self, item: PrimarySchemaRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimarySchemaRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySchemaRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_schema_rule_validator() -> PrimarySchemaRuleValidator:
    return PrimarySchemaRuleValidator(
        rules=[PrimarySchemaRuleCodePrefixRule(prefix="Q"), PrimarySchemaRuleRequiredTimezoneRule(message="primary schema rule needs a value"), PrimarySchemaRuleApprovedGuardRule(limit=86400)],
    )


class PrimarySchemaRuleStore(Protocol):
    """Keeps primary schema rules by code."""

    def find(self, code: str) -> PrimarySchemaRule | None: ...

    def save(self, item: PrimarySchemaRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySchemaRule]: ...


@dataclass
class MemoryPrimarySchemaRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySchemaRule]
    order: list[str]

    def find(self, code: str) -> PrimarySchemaRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySchemaRule) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[PrimarySchemaRule]:
        out: list[PrimarySchemaRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_schema_rule_store() -> PrimarySchemaRuleStore:
    return MemoryPrimarySchemaRuleStore(items={}, order=[])


@dataclass
class CachedPrimarySchemaRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySchemaRuleStore
    entries: dict[str, PrimarySchemaRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySchemaRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySchemaRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySchemaRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySchemaRule]:
        return self.inner.list()


def new_cached_primary_schema_rule_store(
    inner: MemoryPrimarySchemaRuleStore,
    ttl: int,
    clock: Clock,
) -> PrimarySchemaRuleStore:
    return CachedPrimarySchemaRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PrimarySchemaRuleQuery:
    """Selects primary schema rules. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySchemaRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySchemaRule]) -> list[PrimarySchemaRule]:
        matched: list[PrimarySchemaRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_schema_rules(
    store: PrimarySchemaRuleStore,
    query: PrimarySchemaRuleQuery,
) -> list[PrimarySchemaRule]:
    return query.apply(store.list())


class PrimarySchemaRuleStep(Protocol):
    """One step of the primary schema rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySchemaRule, value: float) -> float: ...


@dataclass
class NamePrimarySchemaRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimarySchemaRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimarySchemaRuleBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: PrimarySchemaRule, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredPrimarySchemaRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimarySchemaRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPrimarySchemaRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimarySchemaRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimarySchemaRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimarySchemaRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPrimarySchemaRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimarySchemaRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimarySchemaRuleEngine:
    """Runs the primary schema rule steps in order and keeps a trace of each."""

    steps: list[PrimarySchemaRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimarySchemaRule) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimarySchemaRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_schema_rule_engine(flags: Registry) -> PrimarySchemaRuleEngine:
    return PrimarySchemaRuleEngine(
        steps=[NamePrimarySchemaRuleAdjuster(factors={"west": 1.05, "retail": 1.04, "central": 1.2}), PrimarySchemaRuleBytesScannedOffsetAdjuster(weight=0.34), TieredPrimarySchemaRuleAdjuster(bounds=[1781.0, 8235.0, 9839.0], rates=[1.16, 1.07, 1.04]), FlaggedPrimarySchemaRuleAdjuster(flags=flags, flag="primary-schema-rule-weighted", percent=-0.3), MinimumPrimarySchemaRuleAdjuster(minimum=24.7), CapPrimarySchemaRuleAdjuster(cap=26067.0)],
        trace=[],
        floor=5.0,
        ceiling=48129.6,
    )


@dataclass
class PrimarySchemaRuleReport:
    """Totals of primary schema rules by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_primary_schema_rule_report(
    title: str,
    items: list[PrimarySchemaRule],
    clock: Clock,
) -> PrimarySchemaRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimarySchemaRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimarySchemaRuleDesk:
    """Moves primary schema rules through their life cycle and keeps a journal of what it did."""

    store: PrimarySchemaRuleStore
    validator: PrimarySchemaRuleValidator
    clock: Clock
    journal: list[str]
    engine: PrimarySchemaRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schema rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimarySchemaRuleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schema rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimarySchemaRuleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary schema rule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_schema_rule_desk(
    store: PrimarySchemaRuleStore,
    clock: Clock,
    flags: Registry,
) -> PrimarySchemaRuleDesk:
    return PrimarySchemaRuleDesk(
        store=store,
        validator=default_primary_schema_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_schema_rule_engine(flags),
    )


def merge_primary_schema_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_schema_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-schema-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_schema_drafts_for_rule(items: list[WeightedSchemaDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_schema_rules_from_draft(items: list[WeightedSchemaDraft]) -> list[PrimarySchemaRule]:
    out: list[PrimarySchemaRule] = []
    for item in items:
        derived = new_primary_schema_rule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_primary_schema_rule(item: PrimarySchemaRule) -> str:
    return normalize_primary_schema_score_code(item.code)
