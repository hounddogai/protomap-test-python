"""Adaptive rule set quotas: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveRuleSetQuotaStatus(StrEnum):
    """Where a adaptive rule set quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveRuleSetQuota:
    """A adaptive rule set quota as the rule set team keeps it."""

    code: str
    label: str
    channel: str
    grace_days: int
    region: str
    quantity: int
    minimum: float
    source: str
    budget: float
    retries: int
    status: AdaptiveRuleSetQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRuleSetQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRuleSetQuotaStatus) -> bool:
        match self.status:
            case AdaptiveRuleSetQuotaStatus.REQUESTED:
                match next_:
                    case AdaptiveRuleSetQuotaStatus.GRANTED | AdaptiveRuleSetQuotaStatus.EXPIRED:
                        return True
                return False
            case AdaptiveRuleSetQuotaStatus.GRANTED:
                return next_ == AdaptiveRuleSetQuotaStatus.REVOKED or next_ == AdaptiveRuleSetQuotaStatus.EXPIRED
            case AdaptiveRuleSetQuotaStatus.REVOKED:
                return next_ == AdaptiveRuleSetQuotaStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveRuleSetQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive rule set quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(self.budget * float(self.quantity), 2)

    def copy(self) -> AdaptiveRuleSetQuota:
        return AdaptiveRuleSetQuota(
            code=self.code,
            label=self.label,
            channel=self.channel,
            grace_days=self.grace_days,
            region=self.region,
            quantity=self.quantity,
            minimum=self.minimum,
            source=self.source,
            budget=self.budget,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_rule_set_quota(code: str, label: str) -> AdaptiveRuleSetQuota:
    """Starts a adaptive rule set quota in status requested."""
    return AdaptiveRuleSetQuota(
        code=code,
        label=label,
        channel="",
        grace_days=0,
        region="",
        quantity=0,
        minimum=0.0,
        source="",
        budget=0.0,
        retries=0,
        status=AdaptiveRuleSetQuotaStatus.REQUESTED,
    )


class AdaptiveRuleSetQuotaRule(Protocol):
    """A rule a adaptive rule set quota must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRuleSetQuota) -> list[str]: ...


@dataclass
class AdaptiveRuleSetQuotaLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveRuleSetQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRuleSetQuotaAllowedRegionRule:
    allowed: list[str]

    def check(self, item: AdaptiveRuleSetQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is duplicated"]
        return []


@dataclass
class AdaptiveRuleSetQuotaRequiredChannelRule:
    message: str

    def check(self, item: AdaptiveRuleSetQuota) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRuleSetQuotaCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveRuleSetQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveRuleSetQuotaRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveRuleSetQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRuleSetQuotaRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveRuleSetQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRuleSetQuotaValidator:
    """Runs every rule of a adaptive rule set quota."""

    rules: list[AdaptiveRuleSetQuotaRule]

    def validate(self, item: AdaptiveRuleSetQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveRuleSetQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRuleSetQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_rule_set_quota_validator() -> AdaptiveRuleSetQuotaValidator:
    return AdaptiveRuleSetQuotaValidator(
        rules=[AdaptiveRuleSetQuotaLabelLengthRule(max_length=3600), AdaptiveRuleSetQuotaAllowedRegionRule(allowed=["rolling"]), AdaptiveRuleSetQuotaRequiredChannelRule(message="adaptive rule set quota needs an entry"), AdaptiveRuleSetQuotaCodePrefixRule(prefix="Q"), AdaptiveRuleSetQuotaRequiredLabelRule(message="adaptive rule set quota needs this field"), AdaptiveRuleSetQuotaRequiredCodeRule(message="adaptive rule set quota needs an entry")],
    )


class AdaptiveRuleSetQuotaStore(Protocol):
    """Keeps adaptive rule set quotas by code."""

    def find(self, code: str) -> AdaptiveRuleSetQuota | None: ...

    def save(self, item: AdaptiveRuleSetQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRuleSetQuota]: ...


@dataclass
class MemoryAdaptiveRuleSetQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRuleSetQuota]
    order: list[str]

    def find(self, code: str) -> AdaptiveRuleSetQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRuleSetQuota) -> None:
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

    def list(self) -> list[AdaptiveRuleSetQuota]:
        out: list[AdaptiveRuleSetQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_rule_set_quota_store() -> AdaptiveRuleSetQuotaStore:
    return MemoryAdaptiveRuleSetQuotaStore(items={}, order=[])


@dataclass
class CachedAdaptiveRuleSetQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRuleSetQuotaStore
    entries: dict[str, AdaptiveRuleSetQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRuleSetQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRuleSetQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRuleSetQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRuleSetQuota]:
        return self.inner.list()


def new_cached_adaptive_rule_set_quota_store(
    inner: MemoryAdaptiveRuleSetQuotaStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRuleSetQuotaStore:
    return CachedAdaptiveRuleSetQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRuleSetQuotaQuery:
    """Selects adaptive rule set quotas. Empty fields match all."""

    channel: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRuleSetQuota) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRuleSetQuota]) -> list[AdaptiveRuleSetQuota]:
        matched: list[AdaptiveRuleSetQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_rule_set_quotas(
    store: AdaptiveRuleSetQuotaStore,
    query: AdaptiveRuleSetQuotaQuery,
) -> list[AdaptiveRuleSetQuota]:
    return query.apply(store.list())


class AdaptiveRuleSetQuotaModifier(Protocol):
    """One step of the adaptive rule set quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveRuleSetQuota, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveRuleSetQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveRuleSetQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelAdaptiveRuleSetQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: AdaptiveRuleSetQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveRuleSetQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveRuleSetQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveRuleSetQuotaEngine:
    """Runs the adaptive rule set quota steps in order and keeps a trace of each."""

    steps: list[AdaptiveRuleSetQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveRuleSetQuota) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[AdaptiveRuleSetQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_rule_set_quota_engine(flags: Registry) -> AdaptiveRuleSetQuotaEngine:
    return AdaptiveRuleSetQuotaEngine(
        steps=[FlaggedAdaptiveRuleSetQuotaAdjuster(flags=flags, flag="adaptive-rule-set-quota-primary", percent=5.4), ChannelAdaptiveRuleSetQuotaAdjuster(factors={"central": 0.94}), CapAdaptiveRuleSetQuotaAdjuster(cap=13967.0)],
        trace=[],
        floor=3.3,
        ceiling=63384.4,
    )


@dataclass
class AdaptiveRuleSetQuotaView:
    """How screens and exports show a adaptive rule set quota."""

    code: str
    label_text: str
    channel_text: str
    grace_days: str
    region: str
    quantity: str
    minimum_text: str
    source: str
    budget: str
    retries_text: str
    status_label: str


def to_adaptive_rule_set_quota_view(item: AdaptiveRuleSetQuota) -> AdaptiveRuleSetQuotaView:
    return AdaptiveRuleSetQuotaView(
        code=item.code,
        label_text=item.label,
        channel_text=truncate(item.channel, 40),
        grace_days=str(item.grace_days),
        region=truncate(item.region, 120),
        quantity=str(item.quantity),
        minimum_text=format(item.minimum, ".2f"),
        source=truncate(item.source, 40),
        budget=format(item.budget, ".2f"),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_rule_set_quota_views(items: list[AdaptiveRuleSetQuota]) -> list[AdaptiveRuleSetQuotaView]:
    views: list[AdaptiveRuleSetQuotaView] = []
    for item in items:
        views.append(to_adaptive_rule_set_quota_view(item))
    return views


def sum_adaptive_rule_set_quota_view(view: AdaptiveRuleSetQuotaView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_quantity = int(view.quantity)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_grace_days) + float(parsed_quantity) + parsed_minimum


def merge_adaptive_rule_set_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_adaptive_rule_set_quota(score: float) -> str:
    """Names the band a adaptive rule set quota score falls in."""
    if score < 25.8:
        return "ok"
    if score < 82.5:
        return "high"
    return "low"


def probe_adaptive_rule_set_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-rule-set-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
