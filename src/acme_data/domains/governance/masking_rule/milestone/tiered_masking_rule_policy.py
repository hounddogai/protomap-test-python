"""Tiered masking rule policies: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.score.audit_proposal import AuditProposal
from acme_data.domains.governance.audit.score.pending_audit_entry import normalize_pending_audit_entry_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredMaskingRulePolicyStatus(StrEnum):
    """Where a tiered masking rule policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredMaskingRulePolicy:
    """One tiered masking rule policy, with what the planners need to act on it."""

    code: str
    label: str
    expires_at: int
    retries: int
    duration_minutes: int
    window_days: int
    contact_email: str
    bytes_scanned: int
    null_ratio: float
    status: TieredMaskingRulePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMaskingRulePolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredMaskingRulePolicyStatus) -> bool:
        match self.status:
            case TieredMaskingRulePolicyStatus.REQUESTED:
                return next_ == TieredMaskingRulePolicyStatus.REVOKED
            case TieredMaskingRulePolicyStatus.GRANTED:
                match next_:
                    case TieredMaskingRulePolicyStatus.EXPIRED:
                        return True
                return False
            case TieredMaskingRulePolicyStatus.REVOKED:
                return next_ == TieredMaskingRulePolicyStatus.EXPIRED
        return False

    def move_to(self, next_: TieredMaskingRulePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered masking rule policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered masking rule policy'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.expires_at) + float(self.window_days), 2)

    def copy(self) -> TieredMaskingRulePolicy:
        return TieredMaskingRulePolicy(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            retries=self.retries,
            duration_minutes=self.duration_minutes,
            window_days=self.window_days,
            contact_email=self.contact_email,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_masking_rule_policy(code: str, label: str) -> TieredMaskingRulePolicy:
    """Starts a tiered masking rule policy in status requested."""
    return TieredMaskingRulePolicy(
        code=code,
        label=label,
        expires_at=0,
        retries=0,
        duration_minutes=0,
        window_days=0,
        contact_email="",
        bytes_scanned=0,
        null_ratio=0.0,
        status=TieredMaskingRulePolicyStatus.REQUESTED,
    )


class TieredMaskingRulePolicyRule(Protocol):
    """A rule a tiered masking rule policy must pass. Check returns its problems, or none."""

    def check(self, item: TieredMaskingRulePolicy) -> list[str]: ...


@dataclass
class TieredMaskingRulePolicyDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: TieredMaskingRulePolicy) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class TieredMaskingRulePolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredMaskingRulePolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class TieredMaskingRulePolicyRequiredContactEmailRule:
    message: str

    def check(self, item: TieredMaskingRulePolicy) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredMaskingRulePolicyRequiredCodeRule:
    message: str

    def check(self, item: TieredMaskingRulePolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredMaskingRulePolicyCodeLengthRule:
    max_length: int

    def check(self, item: TieredMaskingRulePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMaskingRulePolicyCodePrefixRule:
    prefix: str

    def check(self, item: TieredMaskingRulePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredMaskingRulePolicyValidator:
    """Runs every rule of a tiered masking rule policy."""

    rules: list[TieredMaskingRulePolicyRule]

    def validate(self, item: TieredMaskingRulePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredMaskingRulePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMaskingRulePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_masking_rule_policy_validator() -> TieredMaskingRulePolicyValidator:
    return TieredMaskingRulePolicyValidator(
        rules=[TieredMaskingRulePolicyDurationMinutesRangeRule(min=255, max=86400), TieredMaskingRulePolicyAllowedCodeRule(allowed=["legacy"]), TieredMaskingRulePolicyRequiredContactEmailRule(message="tiered masking rule policy needs an entry"), TieredMaskingRulePolicyRequiredCodeRule(message="tiered masking rule policy needs a value"), TieredMaskingRulePolicyCodeLengthRule(max_length=255), TieredMaskingRulePolicyCodePrefixRule(prefix="Q")],
    )


class TieredMaskingRulePolicyStore(Protocol):
    """Keeps tiered masking rule policies by code."""

    def find(self, code: str) -> TieredMaskingRulePolicy | None: ...

    def save(self, item: TieredMaskingRulePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMaskingRulePolicy]: ...


@dataclass
class MemoryTieredMaskingRulePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMaskingRulePolicy]
    order: list[str]

    def find(self, code: str) -> TieredMaskingRulePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMaskingRulePolicy) -> None:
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

    def list(self) -> list[TieredMaskingRulePolicy]:
        out: list[TieredMaskingRulePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_masking_rule_policy_store() -> TieredMaskingRulePolicyStore:
    return MemoryTieredMaskingRulePolicyStore(items={}, order=[])


@dataclass
class CachedTieredMaskingRulePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMaskingRulePolicyStore
    entries: dict[str, TieredMaskingRulePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMaskingRulePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMaskingRulePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMaskingRulePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMaskingRulePolicy]:
        return self.inner.list()


def new_cached_tiered_masking_rule_policy_store(
    inner: MemoryTieredMaskingRulePolicyStore,
    ttl: int,
    clock: Clock,
) -> TieredMaskingRulePolicyStore:
    return CachedTieredMaskingRulePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMaskingRulePolicyQuery:
    """Selects tiered masking rule policies. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMaskingRulePolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMaskingRulePolicy]) -> list[TieredMaskingRulePolicy]:
        matched: list[TieredMaskingRulePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_masking_rule_policies(
    store: TieredMaskingRulePolicyStore,
    query: TieredMaskingRulePolicyQuery,
) -> list[TieredMaskingRulePolicy]:
    return query.apply(store.list())


class TieredMaskingRulePolicyModifier(Protocol):
    """One step of the tiered masking rule policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMaskingRulePolicy, value: float) -> float: ...


@dataclass
class PercentTieredMaskingRulePolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredMaskingRulePolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredMaskingRulePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredMaskingRulePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTieredMaskingRulePolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredMaskingRulePolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredMaskingRulePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredMaskingRulePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredMaskingRulePolicyBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: TieredMaskingRulePolicy, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CapTieredMaskingRulePolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredMaskingRulePolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredMaskingRulePolicyEngine:
    """Runs the tiered masking rule policy steps in order and keeps a trace of each."""

    steps: list[TieredMaskingRulePolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredMaskingRulePolicy) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[TieredMaskingRulePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_masking_rule_policy_engine() -> TieredMaskingRulePolicyEngine:
    return TieredMaskingRulePolicyEngine(
        steps=[PercentTieredMaskingRulePolicyAdjuster(percent=21.6), MinimumTieredMaskingRulePolicyAdjuster(minimum=37.3), RoundingTieredMaskingRulePolicyAdjuster(step=0.1), TieredTieredMaskingRulePolicyAdjuster(bounds=[4717.0, 9231.0], rates=[1.14, 1.13]), TieredMaskingRulePolicyBytesScannedOffsetAdjuster(weight=0.12), CapTieredMaskingRulePolicyAdjuster(cap=45366.0)],
        trace=[],
        floor=3.9,
        ceiling=6441.1,
    )


@dataclass
class TieredMaskingRulePolicyView:
    """How screens and exports show a tiered masking rule policy."""

    code: str
    label_text: str
    expires_at_text: str
    retries_text: str
    duration_minutes: str
    window_days: str
    contact_email: str
    bytes_scanned: str
    null_ratio_text: str
    status_label: str


def to_tiered_masking_rule_policy_view(item: TieredMaskingRulePolicy) -> TieredMaskingRulePolicyView:
    return TieredMaskingRulePolicyView(
        code=item.code,
        label_text=item.label,
        expires_at_text=str(item.expires_at),
        retries_text=str(item.retries),
        duration_minutes=str(item.duration_minutes),
        window_days=str(item.window_days),
        contact_email=item.contact_email,
        bytes_scanned=str(item.bytes_scanned),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_masking_rule_policy_views(items: list[TieredMaskingRulePolicy]) -> list[TieredMaskingRulePolicyView]:
    views: list[TieredMaskingRulePolicyView] = []
    for item in items:
        views.append(to_tiered_masking_rule_policy_view(item))
    return views


def sum_tiered_masking_rule_policy_view(view: TieredMaskingRulePolicyView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_retries = int(view.retries_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_expires_at) + float(parsed_retries) + float(parsed_duration_minutes)


@dataclass
class TieredMaskingRulePolicyDesk:
    """Moves tiered masking rule policies through their life cycle and keeps a journal of what it did."""

    store: TieredMaskingRulePolicyStore
    validator: TieredMaskingRulePolicyValidator
    clock: Clock
    journal: list[str]
    engine: TieredMaskingRulePolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered masking rule policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredMaskingRulePolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered masking rule policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredMaskingRulePolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered masking rule policy {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_masking_rule_policy_desk(
    store: TieredMaskingRulePolicyStore,
    clock: Clock,
) -> TieredMaskingRulePolicyDesk:
    return TieredMaskingRulePolicyDesk(
        store=store,
        validator=default_tiered_masking_rule_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_masking_rule_policy_engine(),
    )


def tiered_masking_rule_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_tiered_masking_rule_policy(score: float) -> str:
    """Names the band a tiered masking rule policy score falls in."""
    if score < 32.0:
        return "medium"
    if score < 71.3:
        return "elevated"
    if score < 81.6:
        return "critical"
    if score < 98.0:
        return "watch"
    return "minimal"


def tiered_masking_rule_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_masking_rule_policy_code(code: str) -> str:
    """Puts a tiered masking rule policy code in its canonical TMRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TMRP-"):
        return clean
    return f"TMRP-{clean.replace(' ', '-')}"


def summarize_audit_proposals_for_policy(items: list[AuditProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_tiered_masking_rule_policies_from_proposal(items: list[AuditProposal]) -> list[TieredMaskingRulePolicy]:
    out: list[TieredMaskingRulePolicy] = []
    for item in items:
        derived = new_tiered_masking_rule_policy(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_tiered_masking_rule_policy(item: TieredMaskingRulePolicy) -> str:
    return normalize_pending_audit_entry_code(item.code)
