"""Legacy measure audits: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.baseline.measure_baseline import MeasureBaseline, measure_baseline_bucket
from acme_data.domains.semantic.query_plan.budget.adaptive_query_plan_policy import AdaptiveQueryPlanPolicy
from acme_data.domains.semantic.query_plan.budget.query_plan_budget import query_plan_budget_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyMeasureAuditStatus(StrEnum):
    """Where a legacy measure audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyMeasureAudit:
    """A legacy measure audit as the measure team keeps it."""

    code: str
    name: str
    partition: str
    country: str
    archived: bool
    ceiling: float
    capacity: int
    contact_email: str
    checksum: str
    rate: float
    attempts: int
    status: LegacyMeasureAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMeasureAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyMeasureAuditStatus) -> bool:
        match self.status:
            case LegacyMeasureAuditStatus.REQUESTED:
                return next_ == LegacyMeasureAuditStatus.GRANTED or next_ == LegacyMeasureAuditStatus.EXPIRED
            case LegacyMeasureAuditStatus.GRANTED:
                match next_:
                    case LegacyMeasureAuditStatus.REVOKED | LegacyMeasureAuditStatus.EXPIRED:
                        return True
                return False
            case LegacyMeasureAuditStatus.REVOKED:
                return next_ == LegacyMeasureAuditStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyMeasureAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy measure audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.attempts) * self.ceiling, 2)

    def copy(self) -> LegacyMeasureAudit:
        return LegacyMeasureAudit(
            code=self.code,
            name=self.name,
            partition=self.partition,
            country=self.country,
            archived=self.archived,
            ceiling=self.ceiling,
            capacity=self.capacity,
            contact_email=self.contact_email,
            checksum=self.checksum,
            rate=self.rate,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_measure_audit(code: str, name: str) -> LegacyMeasureAudit:
    """Starts a legacy measure audit in status requested."""
    return LegacyMeasureAudit(
        code=code,
        name=name,
        partition="",
        country="",
        archived=False,
        ceiling=0.0,
        capacity=0,
        contact_email="",
        checksum="",
        rate=0.0,
        attempts=0,
        status=LegacyMeasureAuditStatus.REQUESTED,
    )


class LegacyMeasureAuditRule(Protocol):
    """A rule a legacy measure audit must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMeasureAudit) -> list[str]: ...


@dataclass
class LegacyMeasureAuditNameLengthRule:
    max_length: int

    def check(self, item: LegacyMeasureAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMeasureAuditAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMeasureAudit) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyMeasureAuditRequiredNameRule:
    message: str

    def check(self, item: LegacyMeasureAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMeasureAuditAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: LegacyMeasureAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is duplicated"]
        return []


@dataclass
class LegacyMeasureAuditCodePrefixRule:
    prefix: str

    def check(self, item: LegacyMeasureAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyMeasureAuditValidator:
    """Runs every rule of a legacy measure audit."""

    rules: list[LegacyMeasureAuditRule]

    def validate(self, item: LegacyMeasureAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyMeasureAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMeasureAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_measure_audit_validator() -> LegacyMeasureAuditValidator:
    return LegacyMeasureAuditValidator(
        rules=[LegacyMeasureAuditNameLengthRule(max_length=80), LegacyMeasureAuditAttemptsRangeRule(min=255, max=86400), LegacyMeasureAuditRequiredNameRule(message="legacy measure audit needs an entry"), LegacyMeasureAuditAllowedContactEmailRule(allowed=[]), LegacyMeasureAuditCodePrefixRule(prefix="REF")],
    )


class LegacyMeasureAuditStore(Protocol):
    """Keeps legacy measure audits by code."""

    def find(self, code: str) -> LegacyMeasureAudit | None: ...

    def save(self, item: LegacyMeasureAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMeasureAudit]: ...


@dataclass
class MemoryLegacyMeasureAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMeasureAudit]
    order: list[str]

    def find(self, code: str) -> LegacyMeasureAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMeasureAudit) -> None:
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

    def list(self) -> list[LegacyMeasureAudit]:
        out: list[LegacyMeasureAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_measure_audit_store() -> LegacyMeasureAuditStore:
    return MemoryLegacyMeasureAuditStore(items={}, order=[])


@dataclass
class CachedLegacyMeasureAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMeasureAuditStore
    entries: dict[str, LegacyMeasureAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMeasureAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMeasureAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMeasureAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMeasureAudit]:
        return self.inner.list()


def new_cached_legacy_measure_audit_store(
    inner: MemoryLegacyMeasureAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyMeasureAuditStore:
    return CachedLegacyMeasureAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMeasureAuditQuery:
    """Selects legacy measure audits. Empty fields match all."""

    country: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMeasureAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMeasureAudit]) -> list[LegacyMeasureAudit]:
        matched: list[LegacyMeasureAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_measure_audits(
    store: LegacyMeasureAuditStore,
    query: LegacyMeasureAuditQuery,
) -> list[LegacyMeasureAudit]:
    return query.apply(store.list())


class LegacyMeasureAuditFactor(Protocol):
    """One step of the legacy measure audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMeasureAudit, value: float) -> float: ...


@dataclass
class LegacyMeasureAuditAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: LegacyMeasureAudit, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class TieredLegacyMeasureAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyMeasureAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyMeasureAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyMeasureAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryLegacyMeasureAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LegacyMeasureAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyMeasureAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyMeasureAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLegacyMeasureAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyMeasureAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyMeasureAuditEngine:
    """Runs the legacy measure audit steps in order and keeps a trace of each."""

    steps: list[LegacyMeasureAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyMeasureAudit) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[LegacyMeasureAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_measure_audit_engine() -> LegacyMeasureAuditEngine:
    return LegacyMeasureAuditEngine(
        steps=[LegacyMeasureAuditAttemptsOffsetAdjuster(weight=1.73), TieredLegacyMeasureAuditAdjuster(bounds=[3608.0, 5913.0], rates=[1.0, 1.17]), MinimumLegacyMeasureAuditAdjuster(minimum=27.8), CountryLegacyMeasureAuditAdjuster(factors={"south": 1.22, "central": 0.9, "east": 1.01}), RoundingLegacyMeasureAuditAdjuster(step=0.5), CapLegacyMeasureAuditAdjuster(cap=9331.0)],
        trace=[],
        floor=0.9,
        ceiling=25347.5,
    )


@dataclass
class LegacyMeasureAuditView:
    """How screens and exports show a legacy measure audit."""

    code: str
    name: str
    partition: str
    country_text: str
    archived: str
    ceiling: str
    capacity: str
    contact_email: str
    checksum_text: str
    rate: str
    attempts: str
    status_label: str


def to_legacy_measure_audit_view(item: LegacyMeasureAudit) -> LegacyMeasureAuditView:
    return LegacyMeasureAuditView(
        code=item.code,
        name=truncate(item.name, 64),
        partition=item.partition,
        country_text=item.country,
        archived=f"{item.archived}",
        ceiling=format(item.ceiling, ".2f"),
        capacity=str(item.capacity),
        contact_email=item.contact_email,
        checksum_text=item.checksum,
        rate=format(item.rate, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_measure_audit_views(items: list[LegacyMeasureAudit]) -> list[LegacyMeasureAuditView]:
    views: list[LegacyMeasureAuditView] = []
    for item in items:
        views.append(to_legacy_measure_audit_view(item))
    return views


def sum_legacy_measure_audit_view(view: LegacyMeasureAuditView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_capacity = int(view.capacity)
    parsed_rate = float(view.rate)
    return parsed_ceiling + float(parsed_capacity) + parsed_rate


@dataclass
class LegacyMeasureAuditReport:
    """Totals of legacy measure audits by country."""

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


def build_legacy_measure_audit_report(
    title: str,
    items: list[LegacyMeasureAudit],
    clock: Clock,
) -> LegacyMeasureAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyMeasureAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyMeasureAuditCoordinator:
    """Moves legacy measure audits through their life cycle and keeps a journal of what it did."""

    store: LegacyMeasureAuditStore
    validator: LegacyMeasureAuditValidator
    clock: Clock
    journal: list[str]
    engine: LegacyMeasureAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy measure audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMeasureAuditStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy measure audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMeasureAuditStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy measure audit {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_legacy_measure_audit_coordinator(
    store: LegacyMeasureAuditStore,
    clock: Clock,
) -> LegacyMeasureAuditCoordinator:
    return LegacyMeasureAuditCoordinator(
        store=store,
        validator=default_legacy_measure_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_measure_audit_engine(),
    )


def normalize_legacy_measure_audit_code(code: str) -> str:
    """Puts a legacy measure audit code in its canonical LMA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMA-"):
        return clean
    return f"LMA-{clean.replace(' ', '-')}"


def legacy_measure_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_adaptive_query_plan_policies_for_audit(items: list[AdaptiveQueryPlanPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_legacy_measure_audits_from_policy(items: list[AdaptiveQueryPlanPolicy]) -> list[LegacyMeasureAudit]:
    out: list[LegacyMeasureAudit] = []
    for item in items:
        derived = new_legacy_measure_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_legacy_measure_audit(item: LegacyMeasureAudit) -> str:
    return query_plan_budget_bucket(item.adjusted_volume())


def summarize_measure_baselines_for_audit(items: list[MeasureBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_legacy_measure_audits_from_baseline(items: list[MeasureBaseline]) -> list[LegacyMeasureAudit]:
    out: list[LegacyMeasureAudit] = []
    for item in items:
        derived = new_legacy_measure_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_legacy_measure_audit(item: LegacyMeasureAudit) -> str:
    return measure_baseline_bucket(item.adjusted_volume())
