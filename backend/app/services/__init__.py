"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.apiary_site import ApiarySiteService
from app.services.colony import ColonyService
from app.services.migration import MigrationService
from app.services.floral_period import FloralPeriodService
from app.services.disease_ctrl import DiseaseCtrlService
from app.services.honey_extract import HoneyExtractService
from app.services.filter_station import FilterStationService
from app.services.concentrate import ConcentrateService
from app.services.blending_honey import BlendingHoneyService
from app.services.filling_line import FillingLineService
from app.services.label_design import LabelDesignService
from app.services.spec_migration import (
    LABEL_CREDENTIAL_MODULE,
    SPEC_MIGRATION_MODULE,
    LabelCredentialService,
    SpecMigrationService,
)
from app.services.quality_lab import QualityLabService
from app.services.warehouse_honey import WarehouseHoneyService
from app.services.trace_honey import TraceHoneyService
from app.services.cert_organic import CertOrganicService
from app.services.shipment_honey import ShipmentHoneyService
from app.services.customer_fb import CustomerFbService
from app.services.equip_maint import EquipMaintService

SERVICES: dict[str, BaseModuleService] = {
    "apiary_site": ApiarySiteService(),
    "colony": ColonyService(),
    "migration": MigrationService(),
    "floral_period": FloralPeriodService(),
    "disease_ctrl": DiseaseCtrlService(),
    "honey_extract": HoneyExtractService(),
    "filter_station": FilterStationService(),
    "concentrate": ConcentrateService(),
    "blending_honey": BlendingHoneyService(),
    "filling_line": FillingLineService(),
    "label_design": LabelDesignService(),
    SPEC_MIGRATION_MODULE: SpecMigrationService(),
    LABEL_CREDENTIAL_MODULE: LabelCredentialService(),
    "quality_lab": QualityLabService(),
    "warehouse_honey": WarehouseHoneyService(),
    "trace_honey": TraceHoneyService(),
    "cert_organic": CertOrganicService(),
    "shipment_honey": ShipmentHoneyService(),
    "customer_fb": CustomerFbService(),
    "equip_maint": EquipMaintService(),
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
