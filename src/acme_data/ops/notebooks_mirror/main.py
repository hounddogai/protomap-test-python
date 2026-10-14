"""Command notebooks-mirror mirrors notebooks's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.notebooks_mirror.settle_detector_workflow_name import settle_detector_workflow_name
from acme_data.ops.notebooks_mirror.replay_label_set_expiry_status import replay_label_set_expiry_status
from acme_data.ops.notebooks_mirror.copy_consent_record_lifecycle_kind import copy_consent_record_lifecycle_kind
from acme_data.ops.notebooks_mirror.copy_cohort_code import copy_cohort_code
from acme_data.ops.notebooks_mirror.export_fan_session_id import export_fan_session_id
from acme_data.ops.notebooks_mirror.route_yard_calculation_name import route_yard_calculation_name
from acme_data.ops.notebooks_mirror.propagate_customer_rates_status import propagate_customer_rates_status
from acme_data.ops.notebooks_mirror.forward_admissions_source import forward_admissions_source
from acme_data.ops.notebooks_mirror.push_feature_view_message import push_feature_view_message
from acme_data.ops.notebooks_mirror.settle_lineage_edges_token import settle_lineage_edges_token
from acme_data.ops.notebooks_mirror.export_feature_value_rules_id import export_feature_value_rules_id
from acme_data.ops.notebooks_mirror.export_impact_id import export_impact_id
from acme_data.ops.notebooks_mirror.propagate_notebook_workflow_id import propagate_notebook_workflow_id
from acme_data.ops.notebooks_mirror.push_ticket_subject import push_ticket_subject
from acme_data.ops.notebooks_mirror.forward_detector_id import forward_detector_id
from acme_data.ops.notebooks_mirror.copy_conversation_id import copy_conversation_id
from acme_data.ops.notebooks_mirror.forward_crypto_key_code import forward_crypto_key_code
from acme_data.ops.notebooks_mirror.export_dataset_version_workflow_status import export_dataset_version_workflow_status

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("notebooks-mirror starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await settle_detector_workflow_name(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle detector workflow name failed: %s", error)
            failed += 1
        try:
            await replay_label_set_expiry_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay label set expiry status failed: %s", error)
            failed += 1
        try:
            await copy_consent_record_lifecycle_kind(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy consent record lifecycle kind failed: %s", error)
            failed += 1
        try:
            await copy_cohort_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy cohort code failed: %s", error)
            failed += 1
        try:
            await export_fan_session_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export fan session id failed: %s", error)
            failed += 1
        try:
            await route_yard_calculation_name(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route yard calculation name failed: %s", error)
            failed += 1
        try:
            await propagate_customer_rates_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate customer rates status failed: %s", error)
            failed += 1
        try:
            await forward_admissions_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward admissions source failed: %s", error)
            failed += 1
        try:
            await push_feature_view_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push feature view message failed: %s", error)
            failed += 1
        try:
            await settle_lineage_edges_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle lineage edges token failed: %s", error)
            failed += 1
        try:
            await export_feature_value_rules_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export feature value rules id failed: %s", error)
            failed += 1
        try:
            await export_impact_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export impact id failed: %s", error)
            failed += 1
        try:
            await propagate_notebook_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate notebook workflow id failed: %s", error)
            failed += 1
        try:
            await push_ticket_subject(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push ticket subject failed: %s", error)
            failed += 1
        try:
            await forward_detector_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward detector id failed: %s", error)
            failed += 1
        try:
            await copy_conversation_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy conversation id failed: %s", error)
            failed += 1
        try:
            await forward_crypto_key_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward crypto key code failed: %s", error)
            failed += 1
        try:
            await export_dataset_version_workflow_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export dataset version workflow status failed: %s", error)
            failed += 1
    return failed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", default=os.environ.get("ACME_MESH", "127.0.0.1:15001"))
    parser.add_argument("--tenant", required=True)
    args = parser.parse_args()
    raise SystemExit(1 if asyncio.run(run(args.mesh, args.tenant)) else 0)


if __name__ == "__main__":
    main()
