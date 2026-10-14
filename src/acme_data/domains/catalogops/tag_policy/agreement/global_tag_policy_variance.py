"""Global tag policy variances: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.digest.fallback_tag_policy_digest import (
    FallbackTagPolicyDigest,
    fallback_tag_policy_digest_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalTagPolicyVarianceStatus(StrEnum):
    """Where a global tag policy variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalTagPolicyVariance:
    """One global tag policy variance, with what the planners need to act on it."""

    code: str
    name: str
    null_ratio: float
    minimum: float
    model_id: str
    locale: str
    starts_at: int
    expires_at: int
    job_id: str
    checksum: str
    status: GlobalTagPolicyVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTagPolicyVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalTagPolicyVarianceStatus) -> bool:
        match self.status:
            case GlobalTagPolicyVarianceStatus.DRAFT:
                return next_ == GlobalTagPolicyVarianceStatus.ACTIVE
            case GlobalTagPolicyVarianceStatus.PENDING:
                return next_ == GlobalTagPolicyVarianceStatus.SUSPENDED
            case GlobalTagPolicyVarianceStatus.ACTIVE:
                match next_:
                    case GlobalTagPolicyVarianceStatus.SUSPENDED:
                        return True
                return False
            case GlobalTagPolicyVarianceStatus.SUSPENDED:
                match next_:
                    case GlobalTagPolicyVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTagPolicyVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global tag policy variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'global tag policy variance'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.minimum * float(self.expires_at), 2)

    def copy(self) -> GlobalTagPolicyVariance:
        return GlobalTagPolicyVariance(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            minimum=self.minimum,
            model_id=self.model_id,
            locale=self.locale,
            starts_at=self.starts_at,
            expires_at=self.expires_at,
            job_id=self.job_id,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_tag_policy_variance(code: str, name: str) -> GlobalTagPolicyVariance:
    """Starts a global tag policy variance in status draft."""
    return GlobalTagPolicyVariance(
        code=code,
        name=name,
        null_ratio=0.0,
        minimum=0.0,
        model_id="",
        locale="",
        starts_at=0,
        expires_at=0,
        job_id="",
        checksum="",
        status=GlobalTagPolicyVarianceStatus.DRAFT,
    )


class GlobalTagPolicyVarianceRule(Protocol):
    """A rule a global tag policy variance must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTagPolicyVariance) -> list[str]: ...


@dataclass
class GlobalTagPolicyVarianceAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: GlobalTagPolicyVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is missing"]
        return []


@dataclass
class GlobalTagPolicyVarianceExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalTagPolicyVariance) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalTagPolicyVarianceRequiredNameRule:
    message: str

    def check(self, item: GlobalTagPolicyVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTagPolicyVarianceRequiredLocaleRule:
    message: str

    def check(self, item: GlobalTagPolicyVariance) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTagPolicyVarianceLocaleLengthRule:
    max_length: int

    def check(self, item: GlobalTagPolicyVariance) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTagPolicyVarianceCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTagPolicyVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTagPolicyVarianceValidator:
    """Runs every rule of a global tag policy variance."""

    rules: list[GlobalTagPolicyVarianceRule]

    def validate(self, item: GlobalTagPolicyVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalTagPolicyVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTagPolicyVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_tag_policy_variance_validator() -> GlobalTagPolicyVarianceValidator:
    return GlobalTagPolicyVarianceValidator(
        rules=[GlobalTagPolicyVarianceAllowedLocaleRule(allowed=["primary", "regional", "default"]), GlobalTagPolicyVarianceExpiresAtRangeRule(min=32, max=64), GlobalTagPolicyVarianceRequiredNameRule(message="global tag policy variance needs an entry"), GlobalTagPolicyVarianceRequiredLocaleRule(message="global tag policy variance needs a value"), GlobalTagPolicyVarianceLocaleLengthRule(max_length=120), GlobalTagPolicyVarianceCodePrefixRule(prefix="REF")],
    )


class GlobalTagPolicyVarianceStore(Protocol):
    """Keeps global tag policy variances by code."""

    def find(self, code: str) -> GlobalTagPolicyVariance | None: ...

    def save(self, item: GlobalTagPolicyVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTagPolicyVariance]: ...


@dataclass
class MemoryGlobalTagPolicyVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTagPolicyVariance]
    order: list[str]

    def find(self, code: str) -> GlobalTagPolicyVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTagPolicyVariance) -> None:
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

    def list(self) -> list[GlobalTagPolicyVariance]:
        out: list[GlobalTagPolicyVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_tag_policy_variance_store() -> GlobalTagPolicyVarianceStore:
    return MemoryGlobalTagPolicyVarianceStore(items={}, order=[])


@dataclass
class CachedGlobalTagPolicyVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTagPolicyVarianceStore
    entries: dict[str, GlobalTagPolicyVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTagPolicyVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTagPolicyVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTagPolicyVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTagPolicyVariance]:
        return self.inner.list()


def new_cached_global_tag_policy_variance_store(
    inner: MemoryGlobalTagPolicyVarianceStore,
    ttl: int,
    clock: Clock,
) -> GlobalTagPolicyVarianceStore:
    return CachedGlobalTagPolicyVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTagPolicyVarianceQuery:
    """Selects global tag policy variances. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTagPolicyVariance) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTagPolicyVariance]) -> list[GlobalTagPolicyVariance]:
        matched: list[GlobalTagPolicyVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_tag_policy_variances(
    store: GlobalTagPolicyVarianceStore,
    query: GlobalTagPolicyVarianceQuery,
) -> list[GlobalTagPolicyVariance]:
    return query.apply(store.list())


class GlobalTagPolicyVarianceStep(Protocol):
    """One step of the global tag policy variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalTagPolicyVariance, value: float) -> float: ...


@dataclass
class LocaleGlobalTagPolicyVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: GlobalTagPolicyVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalTagPolicyVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalTagPolicyVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalTagPolicyVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalTagPolicyVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGlobalTagPolicyVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalTagPolicyVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalTagPolicyVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalTagPolicyVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalTagPolicyVarianceEngine:
    """Runs the global tag policy variance steps in order and keeps a trace of each."""

    steps: list[GlobalTagPolicyVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalTagPolicyVariance) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalTagPolicyVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_tag_policy_variance_engine(flags: Registry) -> GlobalTagPolicyVarianceEngine:
    return GlobalTagPolicyVarianceEngine(
        steps=[LocaleGlobalTagPolicyVarianceAdjuster(factors={"north": 1.16, "online": 0.7, "retail": 0.88}), FlaggedGlobalTagPolicyVarianceAdjuster(flags=flags, flag="global-tag-policy-variance-adaptive", percent=0.3), TieredGlobalTagPolicyVarianceAdjuster(bounds=[1915.0, 3622.0, 4325.0, 5854.0], rates=[1.11, 0.93, 1.14, 1.1]), PercentGlobalTagPolicyVarianceAdjuster(percent=24.1), RoundingGlobalTagPolicyVarianceAdjuster(step=1.0)],
        trace=[],
        floor=2.8,
        ceiling=97792.1,
    )


@dataclass
class GlobalTagPolicyVarianceView:
    """How screens and exports show a global tag policy variance."""

    code_text: str
    name: str
    null_ratio_text: str
    minimum: str
    model_id: str
    locale: str
    starts_at: str
    expires_at: str
    job_id: str
    checksum: str
    status_label: str


def to_global_tag_policy_variance_view(item: GlobalTagPolicyVariance) -> GlobalTagPolicyVarianceView:
    return GlobalTagPolicyVarianceView(
        code_text=truncate(item.code, 64),
        name=truncate(item.name, 120),
        null_ratio_text=format(item.null_ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        model_id=item.model_id,
        locale=item.locale,
        starts_at=str(item.starts_at),
        expires_at=str(item.expires_at),
        job_id=item.job_id,
        checksum=truncate(item.checksum, 80),
        status_label=f"{item.status}".upper(),
    )


def to_global_tag_policy_variance_views(items: list[GlobalTagPolicyVariance]) -> list[GlobalTagPolicyVarianceView]:
    views: list[GlobalTagPolicyVarianceView] = []
    for item in items:
        views.append(to_global_tag_policy_variance_view(item))
    return views


def sum_global_tag_policy_variance_view(view: GlobalTagPolicyVarianceView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_minimum = float(view.minimum)
    parsed_starts_at = int(view.starts_at)
    return parsed_null_ratio + parsed_minimum + float(parsed_starts_at)


@dataclass
class GlobalTagPolicyVarianceDesk:
    """Moves global tag policy variances through their life cycle and keeps a journal of what it did."""

    store: GlobalTagPolicyVarianceStore
    validator: GlobalTagPolicyVarianceValidator
    clock: Clock
    journal: list[str]
    engine: GlobalTagPolicyVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global tag policy variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalTagPolicyVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global tag policy variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalTagPolicyVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global tag policy variance {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_tag_policy_variance_desk(
    store: GlobalTagPolicyVarianceStore,
    clock: Clock,
    flags: Registry,
) -> GlobalTagPolicyVarianceDesk:
    return GlobalTagPolicyVarianceDesk(
        store=store,
        validator=default_global_tag_policy_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_global_tag_policy_variance_engine(flags),
    )


def classify_global_tag_policy_variance(score: float) -> str:
    """Names the band a global tag policy variance score falls in."""
    if score < 39.7:
        return "medium"
    if score < 73.2:
        return "elevated"
    return "high"


def global_tag_policy_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_global_tag_policy_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-tag-policy-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_tag_policy_variance_code(code: str) -> str:
    """Puts a global tag policy variance code in its canonical GTPV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTPV-"):
        return clean
    return f"GTPV-{clean.replace(' ', '-')}"


def summarize_fallback_tag_policy_digests_for_variance(items: list[FallbackTagPolicyDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_global_tag_policy_variances_from_digest(
    items: list[FallbackTagPolicyDigest],
) -> list[GlobalTagPolicyVariance]:
    out: list[GlobalTagPolicyVariance] = []
    for item in items:
        derived = new_global_tag_policy_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_global_tag_policy_variance(item: GlobalTagPolicyVariance) -> float:
    return fallback_tag_policy_digest_weight(8, True)
