"""Rolling query cost claims: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.score.strict_storage_tier_forecast import (
    classify_strict_storage_tier_forecast,
)
from acme_data.domains.costops.storage_tier.score.tiered_storage_tier_forecast import TieredStorageTierForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingQueryCostClaimStatus(StrEnum):
    """Where a rolling query cost claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingQueryCostClaim:
    """The record of a rolling query cost claim and its current status."""

    code: str
    label: str
    ceiling: float
    grace_days: int
    country: str
    description: str
    sample_rate: float
    locale: str
    attempts: int
    row_count: int
    status: RollingQueryCostClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingQueryCostClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingQueryCostClaimStatus) -> bool:
        match self.status:
            case RollingQueryCostClaimStatus.CREATED:
                return next_ == RollingQueryCostClaimStatus.VALIDATED or next_ == RollingQueryCostClaimStatus.PUBLISHED
            case RollingQueryCostClaimStatus.VALIDATED:
                match next_:
                    case RollingQueryCostClaimStatus.PUBLISHED | RollingQueryCostClaimStatus.RETIRED:
                        return True
                return False
            case RollingQueryCostClaimStatus.PUBLISHED:
                return next_ == RollingQueryCostClaimStatus.RETIRED
        return False

    def move_to(self, next_: RollingQueryCostClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling query cost claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.attempts) * float(self.grace_days), 2)

    def copy(self) -> RollingQueryCostClaim:
        return RollingQueryCostClaim(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            grace_days=self.grace_days,
            country=self.country,
            description=self.description,
            sample_rate=self.sample_rate,
            locale=self.locale,
            attempts=self.attempts,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rolling_query_cost_claim(code: str, label: str) -> RollingQueryCostClaim:
    """Starts a rolling query cost claim in status created."""
    return RollingQueryCostClaim(
        code=code,
        label=label,
        ceiling=0.0,
        grace_days=0,
        country="",
        description="",
        sample_rate=0.0,
        locale="",
        attempts=0,
        row_count=0,
        status=RollingQueryCostClaimStatus.CREATED,
    )


class RollingQueryCostClaimRule(Protocol):
    """A rule a rolling query cost claim must pass. Check returns its problems, or none."""

    def check(self, item: RollingQueryCostClaim) -> list[str]: ...


@dataclass
class RollingQueryCostClaimGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RollingQueryCostClaim) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class RollingQueryCostClaimDescriptionLengthRule:
    max_length: int

    def check(self, item: RollingQueryCostClaim) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQueryCostClaimLabelLengthRule:
    max_length: int

    def check(self, item: RollingQueryCostClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQueryCostClaimAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RollingQueryCostClaim) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RollingQueryCostClaimValidator:
    """Runs every rule of a rolling query cost claim."""

    rules: list[RollingQueryCostClaimRule]

    def validate(self, item: RollingQueryCostClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingQueryCostClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingQueryCostClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_query_cost_claim_validator() -> RollingQueryCostClaimValidator:
    return RollingQueryCostClaimValidator(
        rules=[RollingQueryCostClaimGraceDaysRangeRule(min=80, max=1000), RollingQueryCostClaimDescriptionLengthRule(max_length=1000), RollingQueryCostClaimLabelLengthRule(max_length=1000), RollingQueryCostClaimAttemptsRangeRule(min=3600, max=86400)],
    )


class RollingQueryCostClaimStore(Protocol):
    """Keeps rolling query cost claims by code."""

    def find(self, code: str) -> RollingQueryCostClaim | None: ...

    def save(self, item: RollingQueryCostClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingQueryCostClaim]: ...


@dataclass
class MemoryRollingQueryCostClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingQueryCostClaim]
    order: list[str]

    def find(self, code: str) -> RollingQueryCostClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingQueryCostClaim) -> None:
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

    def list(self) -> list[RollingQueryCostClaim]:
        out: list[RollingQueryCostClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_query_cost_claim_store() -> RollingQueryCostClaimStore:
    return MemoryRollingQueryCostClaimStore(items={}, order=[])


@dataclass
class CachedRollingQueryCostClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingQueryCostClaimStore
    entries: dict[str, RollingQueryCostClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingQueryCostClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingQueryCostClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingQueryCostClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingQueryCostClaim]:
        return self.inner.list()


def new_cached_rolling_query_cost_claim_store(
    inner: MemoryRollingQueryCostClaimStore,
    ttl: int,
    clock: Clock,
) -> RollingQueryCostClaimStore:
    return CachedRollingQueryCostClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingQueryCostClaimQuery:
    """Selects rolling query cost claims. Empty fields match all."""

    country: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingQueryCostClaim) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingQueryCostClaim]) -> list[RollingQueryCostClaim]:
        matched: list[RollingQueryCostClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_query_cost_claims(
    store: RollingQueryCostClaimStore,
    query: RollingQueryCostClaimQuery,
) -> list[RollingQueryCostClaim]:
    return query.apply(store.list())


@dataclass
class RollingQueryCostClaimView:
    """How screens and exports show a rolling query cost claim."""

    code: str
    label_text: str
    ceiling_text: str
    grace_days: str
    country: str
    description: str
    sample_rate_text: str
    locale: str
    attempts_text: str
    row_count_text: str
    status_label: str


def to_rolling_query_cost_claim_view(item: RollingQueryCostClaim) -> RollingQueryCostClaimView:
    return RollingQueryCostClaimView(
        code=item.code,
        label_text=item.label,
        ceiling_text=format(item.ceiling, ".2f"),
        grace_days=str(item.grace_days),
        country=item.country,
        description=truncate(item.description, 120),
        sample_rate_text=format(item.sample_rate, ".2f"),
        locale=item.locale,
        attempts_text=str(item.attempts),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_query_cost_claim_views(items: list[RollingQueryCostClaim]) -> list[RollingQueryCostClaimView]:
    views: list[RollingQueryCostClaimView] = []
    for item in items:
        views.append(to_rolling_query_cost_claim_view(item))
    return views


def sum_rolling_query_cost_claim_view(view: RollingQueryCostClaimView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_grace_days = int(view.grace_days)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_ceiling + float(parsed_grace_days) + parsed_sample_rate


@dataclass
class RollingQueryCostClaimCoordinator:
    """Moves rolling query cost claims through their life cycle and keeps a journal of what it did."""

    store: RollingQueryCostClaimStore
    validator: RollingQueryCostClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingQueryCostClaimStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingQueryCostClaimStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_rolling_query_cost_claim_coordinator(
    store: RollingQueryCostClaimStore,
    clock: Clock,
) -> RollingQueryCostClaimCoordinator:
    return RollingQueryCostClaimCoordinator(
        store=store,
        validator=default_rolling_query_cost_claim_validator(),
        clock=clock,
        journal=[],
    )


def normalize_rolling_query_cost_claim_code(code: str) -> str:
    """Puts a rolling query cost claim code in its canonical RQCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQCC-"):
        return clean
    return f"RQCC-{clean.replace(' ', '-')}"


def probe_rolling_query_cost_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-query-cost-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_query_cost_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41507.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41507.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_query_cost_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_tiered_storage_tier_forecasts_for_claim(items: list[TieredStorageTierForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_rolling_query_cost_claims_from_forecast(
    items: list[TieredStorageTierForecast],
) -> list[RollingQueryCostClaim]:
    out: list[RollingQueryCostClaim] = []
    for item in items:
        derived = new_rolling_query_cost_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_rolling_query_cost_claim(item: RollingQueryCostClaim) -> str:
    return classify_strict_storage_tier_forecast(item.effective_exposure())
