"""Mirror config sets code: reads acme.configuration.v1.ConfigSetCalculationService/RecalculateConfigSets and hands
what it keeps to the sink of its kind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import grpc

from acme.common.v1 import paging_pb2 as common_v1_paging_pb2
from acme.configuration.v1 import (
    config_set_calculation_service_pb2 as configuration_v1_config_set_calculation_service_pb2,
)
from acme.configuration.v1 import (
    config_set_calculation_service_pb2_grpc as configuration_v1_config_set_calculation_service_pb2_grpc,
)
from acme.customers.v1 import customer_segment_import_service_pb2 as customers_v1_customer_segment_import_service_pb2
from acme.customers.v1 import (
    customer_segment_import_service_pb2_grpc as customers_v1_customer_segment_import_service_pb2_grpc,
)
from acme.customers.v1 import customer_service_pb2 as customers_v1_customer_service_pb2
from acme.customers.v1 import customer_service_pb2_grpc as customers_v1_customer_service_pb2_grpc
from acme.modelregistry.v1 import (
    model_version_calculation_service_pb2 as modelregistry_v1_model_version_calculation_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_calculation_service_pb2_grpc as modelregistry_v1_model_version_calculation_service_pb2_grpc,
)
from acme.modelregistry.v1 import (
    model_version_workflow_service_pb2 as modelregistry_v1_model_version_workflow_service_pb2,
)
from acme.modelregistry.v1 import (
    model_version_workflow_service_pb2_grpc as modelregistry_v1_model_version_workflow_service_pb2_grpc,
)
from acme.modelregistry.v1 import modelregistry_pb2 as modelregistry_v1_modelregistry_pb2

from acme_data.kit.text import normalize


@dataclass(frozen=True)
class MirrorConfigSetsCodeRecord:
    """What mirror_config_sets_code keeps of each RecalculateConfigSets response."""

    currency_code: str
    correlation_id: str


class MirrorConfigSetsCodeSink(Protocol):
    """Where mirror_config_sets_code hands each record."""

    async def send(self, record: MirrorConfigSetsCodeRecord) -> None: ...


class MirrorConfigSetsCodeModelVersionCalculation:
    """Passes records to acme.modelregistry.v1.ModelVersionCalculationService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_calculation_service_pb2_grpc.ModelVersionCalculationServiceStub(
            channel,
        )

    async def send(self, record: MirrorConfigSetsCodeRecord) -> None:
        await self.stub.RecalculateModelVersions(
            modelregistry_v1_model_version_calculation_service_pb2.RecalculateModelVersionsRequest(
                model_version=modelregistry_v1_modelregistry_pb2.ModelVersion(correlation_id=record.currency_code),
            ),
            timeout=5,
        )


class MirrorConfigSetsCodeCustomer:
    """Writes records to acme.customers.v1.CustomerService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_service_pb2_grpc.CustomerServiceStub(channel)

    async def send(self, record: MirrorConfigSetsCodeRecord) -> None:
        await self.stub.ListCustomers(
            customers_v1_customer_service_pb2.ListCustomersRequest(
                page=common_v1_paging_pb2.PageRequest(page_token=record.correlation_id),
            ),
            timeout=5,
        )


class MirrorConfigSetsCodeCustomerSegmentImport:
    """Passes records to acme.customers.v1.CustomerSegmentImportService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = customers_v1_customer_segment_import_service_pb2_grpc.CustomerSegmentImportServiceStub(channel)

    async def send(self, record: MirrorConfigSetsCodeRecord) -> None:
        await self.stub.CancelCustomerSegmentImport(
            customers_v1_customer_segment_import_service_pb2.CancelCustomerSegmentImportRequest(
                customer_segment_id=record.currency_code,
            ),
            timeout=5,
        )


class MirrorConfigSetsCodeModelVersionWorkflow:
    """Writes records to acme.modelregistry.v1.ModelVersionWorkflowService."""

    def __init__(self, channel: grpc.aio.Channel) -> None:
        self.stub = modelregistry_v1_model_version_workflow_service_pb2_grpc.ModelVersionWorkflowServiceStub(channel)

    async def send(self, record: MirrorConfigSetsCodeRecord) -> None:
        await self.stub.ResumeModelVersionWorkflow(
            modelregistry_v1_model_version_workflow_service_pb2.ResumeModelVersionWorkflowRequest(
                model_version_id=record.currency_code,
                reason=record.correlation_id,
            ),
            timeout=5,
        )


async def mirror_config_sets_code(channel: grpc.aio.Channel) -> None:
    """Reads acme.configuration.v1.ConfigSetCalculationService/RecalculateConfigSets and hands what it keeps to the
    sink of its kind.
    """
    origin = configuration_v1_config_set_calculation_service_pb2_grpc.ConfigSetCalculationServiceStub(channel)
    found = await origin.RecalculateConfigSets(
        configuration_v1_config_set_calculation_service_pb2.RecalculateConfigSetsRequest(config_set_id="primary-mirror-config-sets-code"),
        timeout=5,
    )
    record = MirrorConfigSetsCodeRecord(
        currency_code=found.breakdown.currency_code,
        correlation_id=normalize(found.result.correlation_id),
    )
    sinks: dict[str, MirrorConfigSetsCodeSink] = {
        "model-version-calculation": MirrorConfigSetsCodeModelVersionCalculation(channel),
        "customer": MirrorConfigSetsCodeCustomer(channel),
        "customer-segment-import": MirrorConfigSetsCodeCustomerSegmentImport(channel),
        "model-version-workflow": MirrorConfigSetsCodeModelVersionWorkflow(channel),
    }
    await route_mirror_config_sets_code(record, "model-version-workflow", sinks)


async def route_mirror_config_sets_code(
    record: MirrorConfigSetsCodeRecord,
    kind: str,
    sinks: dict[str,
    MirrorConfigSetsCodeSink],
) -> None:
    """Hands a record to the sink registered for its kind."""
    sink = sinks.get(kind)
    if sink is None:
        raise LookupError(f"no sink registered for {kind!r}")
    await sink.send(record)
