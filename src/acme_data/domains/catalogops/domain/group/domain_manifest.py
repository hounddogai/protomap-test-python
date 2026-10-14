"""Domain manifests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainManifestStatus(StrEnum):
    """Where a domain manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DomainManifest:
    """A domain manifest. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    budget: float
    region: str
    quantity: int
    tags: list[str]
    ceiling: float
    contact_email: str
    ratio: float
    model_id: str
    status: DomainManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DomainManifestStatus) -> bool:
        match self.status:
            case DomainManifestStatus.PROPOSED:
                return next_ == DomainManifestStatus.WITHDRAWN
            case DomainManifestStatus.APPROVED:
                match next_:
                    case DomainManifestStatus.WITHDRAWN:
                        return True
                return False
            case DomainManifestStatus.REJECTED:
                match next_:
                    case DomainManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DomainManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(self.budget - self.ratio, 2)

    def copy(self) -> DomainManifest:
        return DomainManifest(
            code=self.code,
            label=self.label,
            approved=self.approved,
            budget=self.budget,
            region=self.region,
            quantity=self.quantity,
            tags=self.tags,
            ceiling=self.ceiling,
            contact_email=self.contact_email,
            ratio=self.ratio,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_domain_manifest(code: str, label: str) -> DomainManifest:
    """Starts a domain manifest in status proposed."""
    return DomainManifest(
        code=code,
        label=label,
        approved=False,
        budget=0.0,
        region="",
        quantity=0,
        tags=[],
        ceiling=0.0,
        contact_email="",
        ratio=0.0,
        model_id="",
        status=DomainManifestStatus.PROPOSED,
    )


class DomainManifestRule(Protocol):
    """A rule a domain manifest must pass. Check returns its problems, or none."""

    def check(self, item: DomainManifest) -> list[str]: ...


@dataclass
class DomainManifestRequiredContactEmailRule:
    message: str

    def check(self, item: DomainManifest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainManifestAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: DomainManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is blocked"]
        return []


@dataclass
class DomainManifestRatioRangeRule:
    min: float
    max: float

    def check(self, item: DomainManifest) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainManifestRequiredLabelRule:
    message: str

    def check(self, item: DomainManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainManifestValidator:
    """Runs every rule of a domain manifest."""

    rules: list[DomainManifestRule]

    def validate(self, item: DomainManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_manifest_validator() -> DomainManifestValidator:
    return DomainManifestValidator(
        rules=[DomainManifestRequiredContactEmailRule(message="domain manifest needs an entry"), DomainManifestAllowedModelIdRule(allowed=[]), DomainManifestRatioRangeRule(min=5.8, max=1075.5), DomainManifestRequiredLabelRule(message="domain manifest needs this field")],
    )


class DomainManifestStore(Protocol):
    """Keeps domain manifests by code."""

    def find(self, code: str) -> DomainManifest | None: ...

    def save(self, item: DomainManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainManifest]: ...


@dataclass
class MemoryDomainManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainManifest]
    order: list[str]

    def find(self, code: str) -> DomainManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainManifest) -> None:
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

    def list(self) -> list[DomainManifest]:
        out: list[DomainManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_manifest_store() -> DomainManifestStore:
    return MemoryDomainManifestStore(items={}, order=[])


@dataclass
class CachedDomainManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainManifestStore
    entries: dict[str, DomainManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainManifest]:
        return self.inner.list()


def new_cached_domain_manifest_store(
    inner: MemoryDomainManifestStore,
    ttl: int,
    clock: Clock,
) -> DomainManifestStore:
    return CachedDomainManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainManifestQuery:
    """Selects domain manifests. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainManifest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainManifest]) -> list[DomainManifest]:
        matched: list[DomainManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_manifests(store: DomainManifestStore, query: DomainManifestQuery) -> list[DomainManifest]:
    return query.apply(store.list())


class DomainManifestModifier(Protocol):
    """One step of the domain manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainManifest, value: float) -> float: ...


@dataclass
class TieredDomainManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDomainManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDomainManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDomainManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainManifestBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: DomainManifest, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class RegionDomainManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DomainManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DomainManifestEngine:
    """Runs the domain manifest steps in order and keeps a trace of each."""

    steps: list[DomainManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DomainManifest) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_domain_manifest_engine(flags: Registry) -> DomainManifestEngine:
    return DomainManifestEngine(
        steps=[TieredDomainManifestAdjuster(bounds=[846.0, 1526.0, 3495.0, 5468.0], rates=[0.96, 0.86, 1.01, 0.89]), FlaggedDomainManifestAdjuster(flags=flags, flag="domain-manifest-batched", percent=-6.1), CapDomainManifestAdjuster(cap=24138.0), PercentDomainManifestAdjuster(percent=-14.3), DomainManifestBudgetOffsetAdjuster(weight=1.12), RegionDomainManifestAdjuster(factors={"online": 1.06, "west": 0.8})],
        trace=[],
        floor=3.7,
        ceiling=90202.6,
    )


@dataclass
class DomainManifestView:
    """How screens and exports show a domain manifest."""

    code: str
    label: str
    approved_text: str
    budget: str
    region: str
    quantity_text: str
    ceiling_text: str
    contact_email: str
    ratio: str
    model_id: str
    status_label: str


def to_domain_manifest_view(item: DomainManifest) -> DomainManifestView:
    return DomainManifestView(
        code=item.code,
        label=item.label,
        approved_text=f"{item.approved}",
        budget=format(item.budget, ".2f"),
        region=truncate(item.region, 64),
        quantity_text=str(item.quantity),
        ceiling_text=format(item.ceiling, ".2f"),
        contact_email=item.contact_email,
        ratio=format(item.ratio, ".2f"),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_domain_manifest_views(items: list[DomainManifest]) -> list[DomainManifestView]:
    views: list[DomainManifestView] = []
    for item in items:
        views.append(to_domain_manifest_view(item))
    return views


def sum_domain_manifest_view(view: DomainManifestView) -> float:
    parsed_budget = float(view.budget)
    parsed_quantity = int(view.quantity_text)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_budget + float(parsed_quantity) + parsed_ceiling


@dataclass
class DomainManifestReport:
    """Totals of domain manifests by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_domain_manifest_report(title: str, items: list[DomainManifest], clock: Clock) -> DomainManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return DomainManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DomainManifestService:
    """Moves domain manifests through their life cycle and keeps a journal of what it did."""

    store: DomainManifestStore
    validator: DomainManifestValidator
    clock: Clock
    journal: list[str]
    engine: DomainManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainManifestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainManifestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain manifest {code} not found")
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


def new_domain_manifest_service(store: DomainManifestStore, clock: Clock, flags: Registry) -> DomainManifestService:
    return DomainManifestService(
        store=store,
        validator=default_domain_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_manifest_engine(flags),
    )


def domain_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_domain_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def domain_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65053.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65053.0:
            break
        spent += amount
        accepted += 1
    return accepted
