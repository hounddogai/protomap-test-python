"""Capped idle cluster claims: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedIdleClusterClaimStatus(StrEnum):
    """Where a capped idle cluster claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedIdleClusterClaim:
    """A capped idle cluster claim as the idle cluster team keeps it."""

    code: str
    name: str
    source: str
    timezone: str
    visible: bool
    contact_email: str
    amount: float
    status: CappedIdleClusterClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIdleClusterClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedIdleClusterClaimStatus) -> bool:
        match self.status:
            case CappedIdleClusterClaimStatus.NEW:
                match next_:
                    case CappedIdleClusterClaimStatus.FAILED:
                        return True
                return False
            case CappedIdleClusterClaimStatus.QUEUED:
                match next_:
                    case CappedIdleClusterClaimStatus.RUNNING:
                        return True
                return False
            case CappedIdleClusterClaimStatus.RUNNING:
                match next_:
                    case CappedIdleClusterClaimStatus.DONE | CappedIdleClusterClaimStatus.FAILED:
                        return True
                return False
            case CappedIdleClusterClaimStatus.DONE:
                return next_ == CappedIdleClusterClaimStatus.FAILED
        return False

    def move_to(self, next_: CappedIdleClusterClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped idle cluster claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> CappedIdleClusterClaim:
        return CappedIdleClusterClaim(
            code=self.code,
            name=self.name,
            source=self.source,
            timezone=self.timezone,
            visible=self.visible,
            contact_email=self.contact_email,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_capped_idle_cluster_claim(code: str, name: str) -> CappedIdleClusterClaim:
    """Starts a capped idle cluster claim in status new."""
    return CappedIdleClusterClaim(
        code=code,
        name=name,
        source="",
        timezone="",
        visible=False,
        contact_email="",
        amount=0.0,
        status=CappedIdleClusterClaimStatus.NEW,
    )


class CappedIdleClusterClaimRule(Protocol):
    """A rule a capped idle cluster claim must pass. Check returns its problems, or none."""

    def check(self, item: CappedIdleClusterClaim) -> list[str]: ...


@dataclass
class CappedIdleClusterClaimSourceLengthRule:
    max_length: int

    def check(self, item: CappedIdleClusterClaim) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIdleClusterClaimCodeLengthRule:
    max_length: int

    def check(self, item: CappedIdleClusterClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedIdleClusterClaimRequiredNameRule:
    message: str

    def check(self, item: CappedIdleClusterClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedIdleClusterClaimValidator:
    """Runs every rule of a capped idle cluster claim."""

    rules: list[CappedIdleClusterClaimRule]

    def validate(self, item: CappedIdleClusterClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedIdleClusterClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedIdleClusterClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_idle_cluster_claim_validator() -> CappedIdleClusterClaimValidator:
    return CappedIdleClusterClaimValidator(
        rules=[CappedIdleClusterClaimSourceLengthRule(max_length=80), CappedIdleClusterClaimCodeLengthRule(max_length=1000), CappedIdleClusterClaimRequiredNameRule(message="capped idle cluster claim needs a value")],
    )


class CappedIdleClusterClaimStore(Protocol):
    """Keeps capped idle cluster claims by code."""

    def find(self, code: str) -> CappedIdleClusterClaim | None: ...

    def save(self, item: CappedIdleClusterClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedIdleClusterClaim]: ...


@dataclass
class MemoryCappedIdleClusterClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedIdleClusterClaim]
    order: list[str]

    def find(self, code: str) -> CappedIdleClusterClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedIdleClusterClaim) -> None:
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

    def list(self) -> list[CappedIdleClusterClaim]:
        out: list[CappedIdleClusterClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_idle_cluster_claim_store() -> CappedIdleClusterClaimStore:
    return MemoryCappedIdleClusterClaimStore(items={}, order=[])


@dataclass
class CachedCappedIdleClusterClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedIdleClusterClaimStore
    entries: dict[str, CappedIdleClusterClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedIdleClusterClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedIdleClusterClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedIdleClusterClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedIdleClusterClaim]:
        return self.inner.list()


def new_cached_capped_idle_cluster_claim_store(
    inner: MemoryCappedIdleClusterClaimStore,
    ttl: int,
    clock: Clock,
) -> CappedIdleClusterClaimStore:
    return CachedCappedIdleClusterClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedIdleClusterClaimQuery:
    """Selects capped idle cluster claims. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedIdleClusterClaim) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedIdleClusterClaim]) -> list[CappedIdleClusterClaim]:
        matched: list[CappedIdleClusterClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_idle_cluster_claims(
    store: CappedIdleClusterClaimStore,
    query: CappedIdleClusterClaimQuery,
) -> list[CappedIdleClusterClaim]:
    return query.apply(store.list())


class CappedIdleClusterClaimModifier(Protocol):
    """One step of the capped idle cluster claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedIdleClusterClaim, value: float) -> float: ...


@dataclass
class TieredCappedIdleClusterClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedIdleClusterClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCappedIdleClusterClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedIdleClusterClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedIdleClusterClaimAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: CappedIdleClusterClaim, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class FlaggedCappedIdleClusterClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedIdleClusterClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedIdleClusterClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedIdleClusterClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCappedIdleClusterClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedIdleClusterClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedIdleClusterClaimEngine:
    """Runs the capped idle cluster claim steps in order and keeps a trace of each."""

    steps: list[CappedIdleClusterClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedIdleClusterClaim) -> float:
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

    def evaluate_all(self, items: list[CappedIdleClusterClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_idle_cluster_claim_engine(flags: Registry) -> CappedIdleClusterClaimEngine:
    return CappedIdleClusterClaimEngine(
        steps=[TieredCappedIdleClusterClaimAdjuster(bounds=[4041.0, 5642.0, 8452.0, 9983.0], rates=[0.81, 1.12, 1.03, 1.02]), PercentCappedIdleClusterClaimAdjuster(percent=15.9), CappedIdleClusterClaimAmountOffsetAdjuster(weight=1.06), FlaggedCappedIdleClusterClaimAdjuster(flags=flags, flag="capped-idle-cluster-claim-capped", percent=2.2), MinimumCappedIdleClusterClaimAdjuster(minimum=43.1), CapCappedIdleClusterClaimAdjuster(cap=10997.0)],
        trace=[],
        floor=2.2,
        ceiling=48311.2,
    )


@dataclass
class CappedIdleClusterClaimView:
    """How screens and exports show a capped idle cluster claim."""

    code: str
    name: str
    source: str
    timezone: str
    visible: str
    contact_email: str
    amount: str
    status_label: str


def to_capped_idle_cluster_claim_view(item: CappedIdleClusterClaim) -> CappedIdleClusterClaimView:
    return CappedIdleClusterClaimView(
        code=item.code,
        name=item.name,
        source=item.source,
        timezone=item.timezone,
        visible=f"{item.visible}",
        contact_email=item.contact_email,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_idle_cluster_claim_views(items: list[CappedIdleClusterClaim]) -> list[CappedIdleClusterClaimView]:
    views: list[CappedIdleClusterClaimView] = []
    for item in items:
        views.append(to_capped_idle_cluster_claim_view(item))
    return views


def sum_capped_idle_cluster_claim_view(view: CappedIdleClusterClaimView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class CappedIdleClusterClaimReport:
    """Totals of capped idle cluster claims by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_capped_idle_cluster_claim_report(
    title: str,
    items: list[CappedIdleClusterClaim],
    clock: Clock,
) -> CappedIdleClusterClaimReport:
    groups: dict[str, list[CappedIdleClusterClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedIdleClusterClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CappedIdleClusterClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedIdleClusterClaimWorkflow:
    """Moves capped idle cluster claims through their life cycle and keeps a journal of what it did."""

    store: CappedIdleClusterClaimStore
    validator: CappedIdleClusterClaimValidator
    clock: Clock
    journal: list[str]
    engine: CappedIdleClusterClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped idle cluster claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedIdleClusterClaimStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped idle cluster claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedIdleClusterClaimStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped idle cluster claim {code} not found")
        result = self.engine.price(item)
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


def new_capped_idle_cluster_claim_workflow(
    store: CappedIdleClusterClaimStore,
    clock: Clock,
    flags: Registry,
) -> CappedIdleClusterClaimWorkflow:
    return CappedIdleClusterClaimWorkflow(
        store=store,
        validator=default_capped_idle_cluster_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_idle_cluster_claim_engine(flags),
    )


def normalize_capped_idle_cluster_claim_code(code: str) -> str:
    """Puts a capped idle cluster claim code in its canonical CICC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CICC-"):
        return clean
    return f"CICC-{clean.replace(' ', '-')}"


def probe_capped_idle_cluster_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-idle-cluster-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_idle_cluster_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
