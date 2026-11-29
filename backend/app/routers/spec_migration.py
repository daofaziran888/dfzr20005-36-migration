"""灌装规格迁移专用路由：回填、重跑、凭据审核与唯一印签资格。

通用资源路由（/api/{module}）继续承担列表/登记/动作；本路由只暴露迁移期
跨实体的领域动作，业务判断全部在 :mod:`app.services.spec_migration` 内完成。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.services.spec_migration import LabelCredentialService, SpecMigrationService

router = APIRouter(prefix="/api/spec-migration", tags=["灌装规格迁移"])


class BackfillPayload(BaseModel):
    raw_spec: str
    fill_id: int | None = None
    source: str = "存量文本"
    remark: str | None = None


class ResolvePendingPayload(BaseModel):
    grams: int
    remark: str | None = None


class CredentialPayload(BaseModel):
    fill_id: int
    spec_text: str
    product_name: str
    ingredients: str
    protocol: str = "克重协议V2"
    shift: str = ""
    corrects_id: int | None = None
    remark: str | None = None
    printed_legacy: bool = False


class QualificationPayload(BaseModel):
    shift: str = ""
    force: bool = False


class IdPayload(BaseModel):
    credential_id: int


def _migration_service() -> SpecMigrationService:
    from app.services import service_for
    from app.services.spec_migration import SPEC_MIGRATION_MODULE
    return service_for(SPEC_MIGRATION_MODULE)  # type: ignore[return-value]


def _credential_service() -> LabelCredentialService:
    from app.services import service_for
    from app.services.spec_migration import LABEL_CREDENTIAL_MODULE
    return service_for(LABEL_CREDENTIAL_MODULE)  # type: ignore[return-value]


def _ok(message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": True, "message": message}
    payload.update(extra)
    return payload


def _fail(message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "message": message}
    payload.update(extra)
    return payload


@router.post("/backfill")
def backfill(payload: BackfillPayload) -> dict[str, Any]:
    """回填一条文本规格；重复回填幂等返回原记录。"""
    entry, created = _migration_service().backfill_spec(
        payload.raw_spec, payload.fill_id,
        source=payload.source, remark=payload.remark or "",
    )
    return _ok("已新建迁移记录" if created else "记录已存在，幂等跳过", entry=entry, created=created)


@router.post("/backfill/from-filling-line")
def backfill_from_filling_line() -> dict[str, Any]:
    """从灌装产线存量批次批量回填规格。"""
    stats = _migration_service().backfill_from_filling_line()
    return _ok("存量灌装规格回填完成", **stats)


@router.post("/rerun")
def rerun_mapping() -> dict[str, Any]:
    """中断/回滚后重跑映射：只刷新结论，不动已审核凭据与印签资格。"""
    stats = _migration_service().rerun_mapping()
    return _ok("映射已重跑，已审核证据与印签资格保持不变", **stats)


@router.post("/pending/{entry_id}/resolve")
def resolve_pending(entry_id: int, payload: ResolvePendingPayload) -> dict[str, Any]:
    """人工核定无单位待核规格。"""
    entry, message = _migration_service().resolve_pending(
        entry_id, payload.grams, remark=payload.remark or "")
    return _ok(message, entry=entry) if entry else _fail(message)


@router.get("/pending")
def list_pending() -> dict[str, Any]:
    """无单位待核、保留原文的规格。"""
    items = _migration_service().pending_specs()
    return _ok(f"待核规格 {len(items)} 条", items=items, total=len(items))


@router.post("/credentials")
def register_credential(payload: CredentialPayload) -> dict[str, Any]:
    """登记标签规格凭据（含 V2 更正配料说明的同规格方案、已印旧版标签）。"""
    entry, message = _credential_service().register_credential(
        fill_id=payload.fill_id, spec_text=payload.spec_text,
        product_name=payload.product_name, ingredients=payload.ingredients,
        protocol=payload.protocol, shift=payload.shift,
        corrects_id=payload.corrects_id, remark=payload.remark or "",
        printed_legacy=payload.printed_legacy,
    )
    return _ok(message, entry=entry) if entry else _fail(message)


@router.post("/credentials/{credential_id}/approve")
def approve_credential(credential_id: int) -> dict[str, Any]:
    """按克重协议 V2 审核通过凭据。"""
    entry, message = _credential_service().approve_credential(credential_id)
    return _ok(message, entry=entry) if entry else _fail(message)


@router.post("/credentials/{credential_id}/print-qualification")
def grant_print(credential_id: int, payload: QualificationPayload) -> dict[str, Any]:
    """签发当前印签资格；同一灌装批次同一实际克重唯一，重复申领被拒绝。"""
    entry, message = _credential_service().grant_print_qualification(
        credential_id, shift=payload.shift, force=payload.force)
    return _ok(message, entry=entry) if entry else _fail(message)


@router.post("/credentials/{credential_id}/revoke-print")
def revoke_print(credential_id: int) -> dict[str, Any]:
    """收回印签资格，随后可按当前实际规格重新签印。"""
    entry, message = _credential_service().revoke_print_qualification(credential_id)
    return _ok(message, entry=entry) if entry else _fail(message)


@router.post("/credentials/{credential_id}/legacy-printed")
def mark_legacy(credential_id: int) -> dict[str, Any]:
    """登记为已印旧版标签，旧标签按原样核对、继续发运。"""
    entry, message = _credential_service().mark_legacy_printed(credential_id)
    return _ok(message, entry=entry) if entry else _fail(message)


@router.post("/credentials/{credential_id}/verify")
def verify_credential(credential_id: int) -> dict[str, Any]:
    """核对实物：旧版按原样核对，新版按克重协议 V2 核对。"""
    return _credential_service().verify_against_actual(credential_id)


@router.get("/printable")
def printable(fill_id: int | None = None) -> dict[str, Any]:
    """查实际能印的标签规格凭据（已审核且持当前印签资格）。"""
    items = _credential_service().printable_credentials(fill_id)
    return _ok(f"可印凭据 {len(items)} 份", items=items, total=len(items))


@router.get("/legacy-printed")
def legacy_printed() -> dict[str, Any]:
    """查已经印出的旧版标签。"""
    items = _credential_service().legacy_printed()
    return _ok(f"已印旧版标签 {len(items)} 份", items=items, total=len(items))


@router.get("/handover")
def handover(fill_id: int, grams: int) -> dict[str, Any]:
    """灌装交接：当班印签 + 另一张仍待审核的同规格方案。"""
    service = _credential_service()
    snapshot = service.handover_snapshot(fill_id, grams)
    snapshot["ok"] = True
    snapshot["存在第二份当前印签资格"] = service.has_second_current_qualification(fill_id, grams)
    return snapshot
