"""Rule set overrides: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.profile.incident_cycle import IncidentCycle
from acme_data.domains.quality.incident.profile.incident_profile import classify_incident_profile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetOverrideStatus(StrEnum):
    """Where a rule set override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RuleSetOverride:
    """The record of a rule set override and its current status."""

    code: str
    title: str
    revision: int
    country: str
    ceiling: float
    rate: float
    attributes: dict[str, str]
    discount: float
    visible: bool
    active: bool
    freshness_hours: int
    status: RuleSetOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetOverrideStatus) -> bool:
        match self.status:
            case RuleSetOverrideStatus.REQUESTED:
                return next_ == RuleSetOverrideStatus.GRANTED or next_ == RuleSetOverrideStatus.EXPIRED
            case RuleSetOverrideStatus.GRANTED:
                return next_ == RuleSetOverrideStatus.REVOKED or next_ == RuleSetOverrideStatus.EXPIRED
            case RuleSetOverrideStatus.REVOKED:
                return next_ == RuleSetOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: RuleSetOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.discount * float(self.revision), 2)

    def copy(self) -> RuleSetOverride:
        return RuleSetOverride(
            code=self.code,
            title=self.title,
            revision=self.revision,
            country=self.country,
            ceiling=self.ceiling,
            rate=self.rate,
            attributes=self.attributes,
            discount=self.discount,
            visible=self.visible,
            active=self.active,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rule_set_override(code: str, title: str) -> RuleSetOverride:
    """Starts a rule set override in status requested."""
    return RuleSetOverride(
        code=code,
        title=title,
        revision=0,
        country="",
        ceiling=0.0,
        rate=0.0,
        attributes={},
        discount=0.0,
        visible=False,
        active=False,
        freshness_hours=0,
        status=RuleSetOverrideStatus.REQUESTED,
    )


class RuleSetOverrideRule(Protocol):
    """A rule a rule set override must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetOverride) -> list[str]: ...


@dataclass
class RuleSetOverrideTitleLengthRule:
    max_length: int

    def check(self, item: RuleSetOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetOverrideRateRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetOverride) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetOverrideCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetOverrideAllowedCountryRule:
    allowed: list[str]

    def check(self, item: RuleSetOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is blocked"]
        return []


@dataclass
class RuleSetOverrideRequiredCountryRule:
    message: str

    def check(self, item: RuleSetOverride) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetOverrideValidator:
    """Runs every rule of a rule set override."""

    rules: list[RuleSetOverrideRule]

    def validate(self, item: RuleSetOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_override_validator() -> RuleSetOverrideValidator:
    return RuleSetOverrideValidator(
        rules=[RuleSetOverrideTitleLengthRule(max_length=64), RuleSetOverrideRateRangeRule(min=4.2, max=3004.2), RuleSetOverrideCodePrefixRule(prefix="X"), RuleSetOverrideAllowedCountryRule(allowed=["manual", "global", "fallback"]), RuleSetOverrideRequiredCountryRule(message="rule set override needs a value")],
    )


class RuleSetOverrideStore(Protocol):
    """Keeps rule set overrides by code."""

    def find(self, code: str) -> RuleSetOverride | None: ...

    def save(self, item: RuleSetOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetOverride]: ...


@dataclass
class MemoryRuleSetOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetOverride]
    order: list[str]

    def find(self, code: str) -> RuleSetOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetOverride) -> None:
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

    def list(self) -> list[RuleSetOverride]:
        out: list[RuleSetOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_override_store() -> RuleSetOverrideStore:
    return MemoryRuleSetOverrideStore(items={}, order=[])


@dataclass
class CachedRuleSetOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetOverrideStore
    entries: dict[str, RuleSetOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetOverride]:
        return self.inner.list()


def new_cached_rule_set_override_store(
    inner: MemoryRuleSetOverrideStore,
    ttl: int,
    clock: Clock,
) -> RuleSetOverrideStore:
    return CachedRuleSetOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetOverrideQuery:
    """Selects rule set overrides. Empty fields match all."""

    country: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetOverride) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetOverride]) -> list[RuleSetOverride]:
        matched: list[RuleSetOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_overrides(store: RuleSetOverrideStore, query: RuleSetOverrideQuery) -> list[RuleSetOverride]:
    return query.apply(store.list())


class RuleSetOverrideAdjuster(Protocol):
    """One step of the rule set override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetOverride, value: float) -> float: ...


@dataclass
class RuleSetOverrideCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: RuleSetOverride, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class FlaggedRuleSetOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRuleSetOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RuleSetOverrideEngine:
    """Runs the rule set override steps in order and keeps a trace of each."""

    steps: list[RuleSetOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetOverride) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_override_engine(flags: Registry) -> RuleSetOverrideEngine:
    return RuleSetOverrideEngine(
        steps=[RuleSetOverrideCeilingOffsetAdjuster(weight=1.33), FlaggedRuleSetOverrideAdjuster(flags=flags, flag="rule-set-override-seasonal", percent=-9.8), MinimumRuleSetOverrideAdjuster(minimum=13.0)],
        trace=[],
        floor=4.4,
        ceiling=87448.1,
    )


@dataclass
class RuleSetOverrideReport:
    """Totals of rule set overrides by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_rule_set_override_report(title: str, items: list[RuleSetOverride], clock: Clock) -> RuleSetOverrideReport:
    groups: dict[str, list[RuleSetOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return RuleSetOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetOverrideService:
    """Moves rule set overrides through their life cycle and keeps a journal of what it did."""

    store: RuleSetOverrideStore
    validator: RuleSetOverrideValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set override {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetOverrideStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetOverrideStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set override {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_rule_set_override_service(
    store: RuleSetOverrideStore,
    clock: Clock,
    flags: Registry,
) -> RuleSetOverrideService:
    return RuleSetOverrideService(
        store=store,
        validator=default_rule_set_override_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_override_engine(flags),
    )


def probe_rule_set_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rule_set_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54895.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54895.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_incident_cycles_for_override(items: list[IncidentCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_rule_set_overrides_from_cycle(items: list[IncidentCycle]) -> list[RuleSetOverride]:
    out: list[RuleSetOverride] = []
    for item in items:
        derived = new_rule_set_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_rule_set_override(item: RuleSetOverride) -> str:
    return classify_incident_profile(item.projected_exposure())
