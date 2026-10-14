"""Export feature value rules id: reads acme.featurestore.v1.FeatureValueValidationService/GetFeatureValueRules and
hands what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.boxoffice.v1 import box_office_sale_query_service_pb2 as boxoffice_v1_box_office_sale_query_service_pb2
from acme.boxoffice.v1 import (
    box_office_sale_query_service_pb2_grpc as boxoffice_v1_box_office_sale_query_service_pb2_grpc,
)
from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.featurestore.v1 import (
    feature_value_validation_service_pb2 as featurestore_v1_feature_value_validation_service_pb2,
)
from acme.featurestore.v1 import (
    feature_value_validation_service_pb2_grpc as featurestore_v1_feature_value_validation_service_pb2_grpc,
)
from acme.forecasting.v1 import forecasting_pb2 as forecasting_v1_forecasting_pb2
from acme.forecasting.v1 import scenario_validation_service_pb2 as forecasting_v1_scenario_validation_service_pb2
from acme.forecasting.v1 import (
    scenario_validation_service_pb2_grpc as forecasting_v1_scenario_validation_service_pb2_grpc,
)
from acme.metrics.v1 import metric_alert_validation_service_pb2 as metrics_v1_metric_alert_validation_service_pb2
from acme.metrics.v1 import (
    metric_alert_validation_service_pb2_grpc as metrics_v1_metric_alert_validation_service_pb2_grpc,
)

from acme_data.platform.rpc import retry_transient


@dataclass(frozen=True)
class ExportFeatureValueRulesIdRecord:
    """What export_feature_value_rules_id keeps of each GetFeatureValueRules response."""

    feature_value_id: str
    kind: str
    correlation_id: str
    source: str


class ExportFeatureValueRulesIdWriter(Protocol):
    """Where export_feature_value_rules_id hands each record."""

    async def deliver(self, record: ExportFeatureValueRulesIdRecord) -> None: ...


class ExportFeatureValueRulesIdBoxOfficeSaleQuery:
    """Writes records to acme.boxoffice.v1.BoxOfficeSaleQueryService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = boxoffice_v1_box_office_sale_query_service_pb2_grpc.BoxOfficeSaleQueryServiceStub(channel)

    async def deliver(self, record: ExportFeatureValueRulesIdRecord) -> None:
        await self.stub.FindBoxOfficeSales(
            boxoffice_v1_box_office_sale_query_service_pb2.FindBoxOfficeSalesRequest(
                filter=boxoffice_v1_box_office_sale_query_service_pb2.FindBoxOfficeSalesRequest.Filter(
                    query=record.correlation_id,
                ),
                page=common_v1_paging_pb2.PageRequest(page_token=record.kind),
            ),
            timeout=15,
        )


class ExportFeatureValueRulesIdMetricAlertValidation:
    """Hands records to acme.metrics.v1.MetricAlertValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = metrics_v1_metric_alert_validation_service_pb2_grpc.MetricAlertValidationServiceStub(channel)

    @retry_transient
    async def deliver(self, record: ExportFeatureValueRulesIdRecord) -> None:
        await self.stub.NormalizeMetricAlert(
            metrics_v1_metric_alert_validation_service_pb2.NormalizeMetricAlertRequest(
                metric_alert_id=record.correlation_id,
                details=metrics_v1_metric_alert_validation_service_pb2.NormalizeMetricAlertRequest.Details(
                    locale=record.feature_value_id,
                ),
            ),
            timeout=15,
        )


class ExportFeatureValueRulesIdScenarioValidation:
    """Sends records to acme.forecasting.v1.ScenarioValidationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = forecasting_v1_scenario_validation_service_pb2_grpc.ScenarioValidationServiceStub(channel)

    @retry_transient
    async def deliver(self, record: ExportFeatureValueRulesIdRecord) -> None:
        await self.stub.ScoreScenario(
            forecasting_v1_scenario_validation_service_pb2.ScoreScenarioRequest(
                scenario=forecasting_v1_forecasting_pb2.Scenario(
                    scenario_id=record.feature_value_id,
                    subject=record.source,
                ),
            ),
            timeout=15,
        )


async def export_feature_value_rules_id(channel: grpc.aio.Channel) -> None:
    """Reads acme.featurestore.v1.FeatureValueValidationService/GetFeatureValueRules and hands what it keeps to the
    sink of its kind.
    """
    origin = featurestore_v1_feature_value_validation_service_pb2_grpc.FeatureValueValidationServiceStub(channel)
    got = await origin.GetFeatureValueRules(
        featurestore_v1_feature_value_validation_service_pb2.GetFeatureValueRulesRequest(feature_value_id="default-export-feature-value-rules-id"),
        timeout=15,
    )
    row = ExportFeatureValueRulesIdRecord(
        feature_value_id=got.feature_value.feature_value_id,
        kind=got.feature_value.kind,
        correlation_id=got.feature_value.correlation_id,
        source=got.feature_value.source,
    )
    await act_on_export_feature_value_rules_id(channel, "scenario-validation", row)


async def act_on_export_feature_value_rules_id(
    channel: grpc.aio.Channel,
    kind: str,
    record: ExportFeatureValueRulesIdRecord,
) -> None:
    """Runs the action registered for kind."""
    actions = {
        "box-office-sale-query": lambda: ExportFeatureValueRulesIdBoxOfficeSaleQuery(channel).deliver(record),
        "metric-alert-validation": lambda: ExportFeatureValueRulesIdMetricAlertValidation(channel).deliver(record),
        "scenario-validation": lambda: ExportFeatureValueRulesIdScenarioValidation(channel).deliver(record),
    }
    action = actions.get(kind)
    if action is None:
        raise LookupError(f"no action for {kind!r}")
    await action()
