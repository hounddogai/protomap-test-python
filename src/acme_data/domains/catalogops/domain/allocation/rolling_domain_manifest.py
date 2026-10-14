"""Rolling domain manifests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingDomainManifestStatus(StrEnum):
    """Where a rolling domain manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingDomainManifest:
    """A rolling domain manifest as the domain team keeps it."""

    code: str
    name: str
    quantity: int
    limit: int
    ceiling: float
    status: RollingDomainManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDomainManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingDomainManifestStatus) -> bool:
        match self.status:
            case RollingDomainManifestStatus.OPEN:
                return next_ == RollingDomainManifestStatus.REOPENED
            case RollingDomainManifestStatus.IN_REVIEW:
                return next_ == RollingDomainManifestStatus.RESOLVED or next_ == RollingDomainManifestStatus.ARCHIVED
            case RollingDomainManifestStatus.RESOLVED:
                return next_ == RollingDomainManifestStatus.REOPENED or next_ == RollingDomainManifestStatus.ARCHIVED
            case RollingDomainManifestStatus.REOPENED:
                return next_ == RollingDomainManifestStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingDomainManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling domain manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling domain manifest'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.quantity) * self.ceiling, 2)

    def copy(self) -> RollingDomainManifest:
        return RollingDomainManifest(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            limit=self.limit,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_domain_manifest(code: str, name: str) -> RollingDomainManifest:
    """Starts a rolling domain manifest in status open."""
    return RollingDomainManifest(
        code=code,
        name=name,
        quantity=0,
        limit=0,
        ceiling=0.0,
        status=RollingDomainManifestStatus.OPEN,
    )


class RollingDomainManifestRule(Protocol):
    """A rule a rolling domain manifest must pass. Check returns its problems, or none."""

    def check(self, item: RollingDomainManifest) -> list[str]: ...


@dataclass
class RollingDomainManifestLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingDomainManifest) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingDomainManifestQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RollingDomainManifest) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class RollingDomainManifestNameLengthRule:
    max_length: int

    def check(self, item: RollingDomainManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDomainManifestRequiredNameRule:
    message: str

    def check(self, item: RollingDomainManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDomainManifestCodePrefixRule:
    prefix: str

    def check(self, item: RollingDomainManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingDomainManifestValidator:
    """Runs every rule of a rolling domain manifest."""

    rules: list[RollingDomainManifestRule]

    def validate(self, item: RollingDomainManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingDomainManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDomainManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_domain_manifest_validator() -> RollingDomainManifestValidator:
    return RollingDomainManifestValidator(
        rules=[RollingDomainManifestLimitRangeRule(min=3600, max=86400), RollingDomainManifestQuantityRangeRule(min=255, max=1000), RollingDomainManifestNameLengthRule(max_length=16), RollingDomainManifestRequiredNameRule(message="rolling domain manifest needs an entry"), RollingDomainManifestCodePrefixRule(prefix="OPS")],
    )


class RollingDomainManifestStore(Protocol):
    """Keeps rolling domain manifests by code."""

    def find(self, code: str) -> RollingDomainManifest | None: ...

    def save(self, item: RollingDomainManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDomainManifest]: ...


@dataclass
class MemoryRollingDomainManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDomainManifest]
    order: list[str]

    def find(self, code: str) -> RollingDomainManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDomainManifest) -> None:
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

    def list(self) -> list[RollingDomainManifest]:
        out: list[RollingDomainManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_domain_manifest_store() -> RollingDomainManifestStore:
    return MemoryRollingDomainManifestStore(items={}, order=[])


@dataclass
class CachedRollingDomainManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDomainManifestStore
    entries: dict[str, RollingDomainManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDomainManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDomainManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDomainManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDomainManifest]:
        return self.inner.list()


def new_cached_rolling_domain_manifest_store(
    inner: MemoryRollingDomainManifestStore,
    ttl: int,
    clock: Clock,
) -> RollingDomainManifestStore:
    return CachedRollingDomainManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDomainManifestQuery:
    """Selects rolling domain manifests. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDomainManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDomainManifest]) -> list[RollingDomainManifest]:
        matched: list[RollingDomainManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_domain_manifests(
    store: RollingDomainManifestStore,
    query: RollingDomainManifestQuery,
) -> list[RollingDomainManifest]:
    return query.apply(store.list())


class RollingDomainManifestModifier(Protocol):
    """One step of the rolling domain manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDomainManifest, value: float) -> float: ...


@dataclass
class PercentRollingDomainManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingDomainManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollingDomainManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDomainManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingDomainManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDomainManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollingDomainManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingDomainManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingDomainManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDomainManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingDomainManifestEngine:
    """Runs the rolling domain manifest steps in order and keeps a trace of each."""

    steps: list[RollingDomainManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingDomainManifest) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[RollingDomainManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_domain_manifest_engine(flags: Registry) -> RollingDomainManifestEngine:
    return RollingDomainManifestEngine(
        steps=[PercentRollingDomainManifestAdjuster(percent=13.3), FlaggedRollingDomainManifestAdjuster(flags=flags, flag="rolling-domain-manifest-tiered", percent=-4.6), RoundingRollingDomainManifestAdjuster(step=0.5), TieredRollingDomainManifestAdjuster(bounds=[635.0, 6498.0], rates=[1.07, 0.8]), MinimumRollingDomainManifestAdjuster(minimum=22.8)],
        trace=[],
        floor=2.9,
        ceiling=27566.6,
    )


@dataclass
class RollingDomainManifestView:
    """How screens and exports show a rolling domain manifest."""

    code: str
    name: str
    quantity: str
    limit: str
    ceiling: str
    status_label: str


def to_rolling_domain_manifest_view(item: RollingDomainManifest) -> RollingDomainManifestView:
    return RollingDomainManifestView(
        code=truncate(item.code, 40),
        name=item.name,
        quantity=str(item.quantity),
        limit=str(item.limit),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_domain_manifest_views(items: list[RollingDomainManifest]) -> list[RollingDomainManifestView]:
    views: list[RollingDomainManifestView] = []
    for item in items:
        views.append(to_rolling_domain_manifest_view(item))
    return views


def sum_rolling_domain_manifest_view(view: RollingDomainManifestView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_limit = int(view.limit)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_quantity) + float(parsed_limit) + parsed_ceiling


def merge_rolling_domain_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rolling_domain_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-domain-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_domain_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_rolling_domain_manifest_code(code: str) -> str:
    """Puts a rolling domain manifest code in its canonical RDM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDM-"):
        return clean
    return f"RDM-{clean.replace(' ', '-')}"
