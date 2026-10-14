"""Command experimentation-sweeper sweepers experimentation's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.experimentation_sweeper.copy_funnels_message import copy_funnels_message
from acme_data.ops.experimentation_sweeper.mirror_config_sets_code import mirror_config_sets_code
from acme_data.ops.experimentation_sweeper.propagate_entity_status import propagate_entity_status
from acme_data.ops.experimentation_sweeper.mirror_crypto_key_message import mirror_crypto_key_message
from acme_data.ops.experimentation_sweeper.replay_consent_records_status import replay_consent_records_status
from acme_data.ops.experimentation_sweeper.push_model_version_workflow_id import push_model_version_workflow_id
from acme_data.ops.experimentation_sweeper.propagate_box_office_sale_message import propagate_box_office_sale_message
from acme_data.ops.experimentation_sweeper.mirror_registered_model_workflow_id import (
    mirror_registered_model_workflow_id,
)
from acme_data.ops.experimentation_sweeper.settle_label_sets_message import settle_label_sets_message
from acme_data.ops.experimentation_sweeper.route_data_share_code import route_data_share_code
from acme_data.ops.experimentation_sweeper.propagate_pending_forecast_models_message import (
    propagate_pending_forecast_models_message,
)
from acme_data.ops.experimentation_sweeper.copy_model_versions_id import copy_model_versions_id
from acme_data.ops.experimentation_sweeper.carry_registered_model_totals_id import carry_registered_model_totals_id
from acme_data.ops.experimentation_sweeper.mirror_products_token import mirror_products_token
from acme_data.ops.experimentation_sweeper.relay_consent_record_decision_message import (
    relay_consent_record_decision_message,
)
from acme_data.ops.experimentation_sweeper.hand_off_deployment_message import hand_off_deployment_message
from acme_data.ops.experimentation_sweeper.mirror_pipeline_title import mirror_pipeline_title
from acme_data.ops.experimentation_sweeper.hand_off_driver_home_id import hand_off_driver_home_id
from acme_data.ops.experimentation_sweeper.sync_pipeline_run_workflow_id import sync_pipeline_run_workflow_id
from acme_data.ops.experimentation_sweeper.hand_off_care_plan_message import hand_off_care_plan_message
from acme_data.ops.experimentation_sweeper.replay_impact_import_status_id import replay_impact_import_status_id
from acme_data.ops.experimentation_sweeper.propagate_price_lists_message import propagate_price_lists_message
from acme_data.ops.experimentation_sweeper.backfill_deployment_id import backfill_deployment_id
from acme_data.ops.experimentation_sweeper.carry_drivers_status import carry_drivers_status
from acme_data.ops.experimentation_sweeper.backfill_show_id import backfill_show_id
from acme_data.ops.experimentation_sweeper.copy_workspaces_status import copy_workspaces_status

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("experimentation-sweeper starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await copy_funnels_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy funnels message failed: %s", error)
            failed += 1
        try:
            await mirror_config_sets_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror config sets code failed: %s", error)
            failed += 1
        try:
            await propagate_entity_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate entity status failed: %s", error)
            failed += 1
        try:
            await mirror_crypto_key_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror crypto key message failed: %s", error)
            failed += 1
        try:
            await replay_consent_records_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay consent records status failed: %s", error)
            failed += 1
        try:
            await push_model_version_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push model version workflow id failed: %s", error)
            failed += 1
        try:
            await propagate_box_office_sale_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate box office sale message failed: %s", error)
            failed += 1
        try:
            await mirror_registered_model_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror registered model workflow id failed: %s", error)
            failed += 1
        try:
            await settle_label_sets_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle label sets message failed: %s", error)
            failed += 1
        try:
            await route_data_share_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route data share code failed: %s", error)
            failed += 1
        try:
            await propagate_pending_forecast_models_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate pending forecast models message failed: %s", error)
            failed += 1
        try:
            await copy_model_versions_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy model versions id failed: %s", error)
            failed += 1
        try:
            await carry_registered_model_totals_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry registered model totals id failed: %s", error)
            failed += 1
        try:
            await mirror_products_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror products token failed: %s", error)
            failed += 1
        try:
            await relay_consent_record_decision_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay consent record decision message failed: %s", error)
            failed += 1
        try:
            await hand_off_deployment_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off deployment message failed: %s", error)
            failed += 1
        try:
            await mirror_pipeline_title(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror pipeline title failed: %s", error)
            failed += 1
        try:
            await hand_off_driver_home_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off driver home id failed: %s", error)
            failed += 1
        try:
            await sync_pipeline_run_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync pipeline run workflow id failed: %s", error)
            failed += 1
        try:
            await hand_off_care_plan_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off care plan message failed: %s", error)
            failed += 1
        try:
            await replay_impact_import_status_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay impact import status id failed: %s", error)
            failed += 1
        try:
            await propagate_price_lists_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate price lists message failed: %s", error)
            failed += 1
        try:
            await backfill_deployment_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill deployment id failed: %s", error)
            failed += 1
        try:
            await carry_drivers_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry drivers status failed: %s", error)
            failed += 1
        try:
            await backfill_show_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill show id failed: %s", error)
            failed += 1
        try:
            await copy_workspaces_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy workspaces status failed: %s", error)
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
