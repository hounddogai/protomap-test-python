"""Command costops-reconciler reconcilers costops's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.costops_reconciler.settle_funnels_token import settle_funnels_token
from acme_data.ops.costops_reconciler.replay_deployment_import_message import replay_deployment_import_message
from acme_data.ops.costops_reconciler.push_collections_id import push_collections_id
from acme_data.ops.costops_reconciler.carry_lineage_edge_status import carry_lineage_edge_status
from acme_data.ops.costops_reconciler.mirror_demand_forecast_approval_status import (
    mirror_demand_forecast_approval_status,
)
from acme_data.ops.costops_reconciler.route_households_message import route_households_message
from acme_data.ops.costops_reconciler.export_box_office_sale_status import export_box_office_sale_status
from acme_data.ops.costops_reconciler.route_labeling_tasks_token import route_labeling_tasks_token
from acme_data.ops.costops_reconciler.settle_customer_segment_report_status import settle_customer_segment_report_status
from acme_data.ops.costops_reconciler.export_label_set_id import export_label_set_id
from acme_data.ops.costops_reconciler.relay_pipelines_token import relay_pipelines_token
from acme_data.ops.costops_reconciler.forward_loan_applications_token import forward_loan_applications_token
from acme_data.ops.costops_reconciler.sync_cash_position_id import sync_cash_position_id
from acme_data.ops.costops_reconciler.sync_workspaces_timezone import sync_workspaces_timezone
from acme_data.ops.costops_reconciler.sync_analytics_events_message import sync_analytics_events_message
from acme_data.ops.costops_reconciler.mirror_detector_id import mirror_detector_id
from acme_data.ops.costops_reconciler.route_pipelines_message import route_pipelines_message
from acme_data.ops.costops_reconciler.relay_pipelines_message import relay_pipelines_message
from acme_data.ops.costops_reconciler.hand_off_deployment_decision_status import hand_off_deployment_decision_status
from acme_data.ops.costops_reconciler.export_households_id import export_households_id
from acme_data.ops.costops_reconciler.export_pipeline_run_workflow_subject import export_pipeline_run_workflow_subject
from acme_data.ops.costops_reconciler.replay_metric_alert_status import replay_metric_alert_status
from acme_data.ops.costops_reconciler.relay_trip_id import relay_trip_id
from acme_data.ops.costops_reconciler.backfill_customer_code import backfill_customer_code
from acme_data.ops.costops_reconciler.hand_off_rate_limits_status import hand_off_rate_limits_status

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("costops-reconciler starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await settle_funnels_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle funnels token failed: %s", error)
            failed += 1
        try:
            await replay_deployment_import_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay deployment import message failed: %s", error)
            failed += 1
        try:
            await push_collections_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push collections id failed: %s", error)
            failed += 1
        try:
            await carry_lineage_edge_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry lineage edge status failed: %s", error)
            failed += 1
        try:
            await mirror_demand_forecast_approval_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror demand forecast approval status failed: %s", error)
            failed += 1
        try:
            await route_households_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route households message failed: %s", error)
            failed += 1
        try:
            await export_box_office_sale_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export box office sale status failed: %s", error)
            failed += 1
        try:
            await route_labeling_tasks_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route labeling tasks token failed: %s", error)
            failed += 1
        try:
            await settle_customer_segment_report_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle customer segment report status failed: %s", error)
            failed += 1
        try:
            await export_label_set_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export label set id failed: %s", error)
            failed += 1
        try:
            await relay_pipelines_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay pipelines token failed: %s", error)
            failed += 1
        try:
            await forward_loan_applications_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward loan applications token failed: %s", error)
            failed += 1
        try:
            await sync_cash_position_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync cash position id failed: %s", error)
            failed += 1
        try:
            await sync_workspaces_timezone(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync workspaces timezone failed: %s", error)
            failed += 1
        try:
            await sync_analytics_events_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync analytics events message failed: %s", error)
            failed += 1
        try:
            await mirror_detector_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror detector id failed: %s", error)
            failed += 1
        try:
            await route_pipelines_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route pipelines message failed: %s", error)
            failed += 1
        try:
            await relay_pipelines_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay pipelines message failed: %s", error)
            failed += 1
        try:
            await hand_off_deployment_decision_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off deployment decision status failed: %s", error)
            failed += 1
        try:
            await export_households_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export households id failed: %s", error)
            failed += 1
        try:
            await export_pipeline_run_workflow_subject(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export pipeline run workflow subject failed: %s", error)
            failed += 1
        try:
            await replay_metric_alert_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay metric alert status failed: %s", error)
            failed += 1
        try:
            await relay_trip_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay trip id failed: %s", error)
            failed += 1
        try:
            await backfill_customer_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill customer code failed: %s", error)
            failed += 1
        try:
            await hand_off_rate_limits_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off rate limits status failed: %s", error)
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
