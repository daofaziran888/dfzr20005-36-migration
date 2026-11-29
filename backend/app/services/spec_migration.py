"""灌装规格迁移与标签规格凭据领域服务（克重协议 V2）。

迁移期的核心约束全部落在本模块：

- 存量规格按文本回填：能明确换算单位的按等量归并到标准克重，无法判定单位的
  标为「待核」并保留原文（见 :mod:`app.weight`）；
- 回填是幂等的：同一条原始规格重复回填、中断后续跑、配置回滚后重跑，
  已审核证据和已发印签资格都不会被改写或重复生成；
- 标签审核切换到克重协议 V2，凭据按「迁移后的可用标签规格凭据」实际签印；
- 同一灌装批次的同一实际克重，全局最多只能有一份「当前印签资格」，
  0.5 千克与 500 克归并到同一克重键，第二份当前资格会被拒绝；
- 已印出的旧版标签仍可按原样核对、继续发运，不参与唯一资格争抢。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store
from app.weight import parse_weight, same_actual_weight, weight_key

# 迁移回填表与标签凭据表都挂在内存仓库下，随服务单例共享。
SPEC_MIGRATION_MODULE = "spec_migration"
LABEL_CREDENTIAL_MODULE = "label_credential"

# 凭据审核状态：在审（尚未通过审核）/ 已验（审核通过，可作为可用凭据）/ 已撤回。
CREDENTIAL_REVIEWING = "在审"
CREDENTIAL_VERIFIED = "已验"
CREDENTIAL_WITHDRAWN = "已撤回"

MIGRATION_STATUSES = ["待回填", "已迁移", "待核"]


class SpecMigrationService(BaseModuleService):
    """灌装规格回填：文本规格 -> 克重协议 V2 标准克重。"""

    MODULE = SPEC_MIGRATION_MODULE
    ENTITY = "灌装规格迁移记录"
    LIST_FIELDS = [
        "原始规格文本", "关联灌装批次", "标准克重", "克重键", "容差克重",
        "迁移状态", "协议版本", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["原始规格文本"]
    STATUS_ORDER = MIGRATION_STATUSES
    ACTION_RULES = {"重跑映射": "待回填"}
    NEGATIVE_ACTIONS: list[str] = []

    # ------------------------------------------------------------------ 回填
    def backfill_spec(
        self,
        raw_spec: str,
        fill_id: int | None,
        *,
        source: str = "存量文本",
        remark: str = "",
    ) -> tuple[dict[str, Any], bool]:
        """回填一条原始规格文本。

        Returns ``(记录, 是否新建)``。同一 (灌装批次, 原文) 已存在时幂等返回原记录，
        中断/回滚后重跑不会产生重复行，也不会覆盖已审核凭据依赖的克重结论。
        """
        text = str(raw_spec or "").strip()
        existing = self._find_raw(fill_id, text)
        if existing is not None:
            return existing, False

        parsed = parse_weight(text)
        rows = store.rows(self.MODULE)
        entry: dict[str, Any] = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "原始规格文本": text,
            "关联灌装批次": fill_id,
            "标准克重": parsed.canonical,
            "克重克数": parsed.grams,
            "克重键": parsed.weight_key,
            "容差克重": parsed.tolerance_g,
            "迁移状态": parsed.status,
            "迁移结论": parsed.reason,
            "来源": source,
            "协议版本": "克重协议V2",
            "登记编号": f"MIGW-{max((int(row.get('id', 0)) for row in rows), default=0) + 1:04d}",
            "负责人": "迁移回填任务",
            "生效版本": "V2.0",
            "备注说明": remark or parsed.reason,
            # 通用列表/动作骨架依赖的字段。
            "status": parsed.status,
            "pending": parsed.status == "待核",
            "abnormal": parsed.status == "待核",
        }
        rows.append(entry)
        return entry, True

    def backfill_from_filling_line(self) -> dict[str, int]:
        """从灌装产线现有批次回填瓶型规格与灌装量，返回新增/幂等计数。"""
        created = 0
        reused = 0
        for fill in store.rows("filling_line"):
            fill_id = int(fill["id"])
            for field in ("瓶型规格", "灌装量"):
                raw = fill.get(field)
                if not str(raw or "").strip():
                    continue
                _, is_new = self.backfill_spec(
                    str(raw), fill_id, source=f"灌装产线.{field}",
                    remark=f"取自灌装批次 {fill_id} 的{field}",
                )
                if is_new:
                    created += 1
                else:
                    reused += 1
        return {"created": created, "reused": reused}

    def rerun_mapping(self) -> dict[str, int]:
        """中断恢复/配置回滚后重跑映射。

        只对原始文本重新解析并刷新「待核/已迁移」结论；不删除任何记录、
        不动已审核标签凭据和已发印签资格。已确认等量使用的规格结论保持稳定。
        """
        refreshed = 0
        pending = 0
        for row in store.rows(self.MODULE):
            parsed = parse_weight(row.get("原始规格文本"))
            row["标准克重"] = parsed.canonical
            row["克重克数"] = parsed.grams
            row["克重键"] = parsed.weight_key
            row["容差克重"] = parsed.tolerance_g
            row["迁移状态"] = parsed.status
            row["迁移结论"] = parsed.reason
            row["status"] = parsed.status
            row["pending"] = parsed.status == "待核"
            row["abnormal"] = parsed.status == "待核"
            refreshed += 1
            if parsed.status == "待核":
                pending += 1
        return {"refreshed": refreshed, "pending": pending}

    def resolve_pending(self, entry_id: int, grams: int, *, remark: str = "") -> tuple[dict[str, Any] | None, str]:
        """人工核定待核记录：补齐单位结论（裸数字 500 核定为 500 克等）。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"迁移记录 {entry_id} 不存在"
        if entry.get("迁移状态") != "待核":
            return None, f"迁移记录 {entry_id} 不是待核状态，无需人工核定"
        try:
            grams = int(grams)
        except (ValueError, TypeError):
            return None, f"核定克重无效：{grams}"
        if grams <= 0:
            return None, "核定克重必须为正整数克"
        entry["克重克数"] = grams
        entry["标准克重"] = f"{grams}克"
        entry["克重键"] = weight_key(grams)
        entry["迁移状态"] = "已迁移"
        entry["迁移结论"] = f"人工核定为 {grams} 克；{remark}".strip("；")
        entry["备注说明"] = entry["迁移结论"]
        entry["status"] = "已迁移"
        entry["pending"] = False
        entry["abnormal"] = False
        return entry, "待核规格已人工核定"

    # ------------------------------------------------------------------ 查询
    def pending_specs(self) -> list[dict[str, Any]]:
        """无单位待核、保留原文的规格。"""
        return [row for row in store.rows(self.MODULE) if row.get("迁移状态") == "待核"]

    def _find_raw(self, fill_id: int | None, text: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if str(row.get("原始规格文本", "")).strip() != text:
                continue
            if fill_id is None or row.get("关联灌装批次") is None:
                if fill_id == row.get("关联灌装批次"):
                    return row
            elif int(row.get("关联灌装批次") or 0) == int(fill_id):
                return row
        return None

    # ------------------------------------------------------------- 骨架适配
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """迁移表只接受回填接口，避免通用登记写入缺字段的记录。"""
        return None, ["灌装规格迁移请使用 /api/spec-migration/backfill 回填接口"]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """覆盖骨架：迁移记录不走通用状态机，重跑映射是全量幂等动作。"""
        if action == "重跑映射":
            stats = self.rerun_mapping()
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            return entry, (
                f"映射已重跑 {stats['refreshed']} 条，待核 {stats['pending']} 条；"
                "已审核凭据与印签资格保持不变"
            )
        return None, "迁移记录仅支持「重跑映射」；待核规格请走人工核定接口"


class LabelCredentialService(BaseModuleService):
    """标签规格凭据：标签审核切换到克重协议 V2 后的凭据与唯一印签资格。"""

    MODULE = LABEL_CREDENTIAL_MODULE
    ENTITY = "标签规格凭据"
    LIST_FIELDS = [
        "凭据编号", "协议版本", "关联灌装批次", "规格原文", "标准克重", "克重键",
        "审核状态", "当前印签资格", "已印旧版", "班次", "更正自凭据",
        "产品名称", "配料表", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联灌装批次", "规格原文", "产品名称", "配料表"]
    STATUS_ORDER = [CREDENTIAL_REVIEWING, CREDENTIAL_VERIFIED, CREDENTIAL_WITHDRAWN]
    ACTION_RULES = {
        "提交审核": CREDENTIAL_REVIEWING,
        "审核通过": CREDENTIAL_VERIFIED,
        "撤回凭据": CREDENTIAL_WITHDRAWN,
    }
    NEGATIVE_ACTIONS = ["撤回凭据"]

    # ---------------------------------------------------------- 凭据登记/审核
    def register_credential(
        self,
        *,
        fill_id: int,
        spec_text: str,
        product_name: str,
        ingredients: str,
        protocol: str = "克重协议V2",
        shift: str = "",
        corrects_id: int | None = None,
        remark: str = "",
        printed_legacy: bool = False,
    ) -> tuple[dict[str, Any] | None, str]:
        """登记一张标签规格凭据（如新 V2 更正配料说明的同规格方案）。

        凭据创建时按克重协议 V2 解析规格；无单位的规格只能先进入在审/待核，
        不能据此签印。``printed_legacy`` 用于登记已经印出的旧版标签。
        """
        try:
            fid = int(fill_id)
        except (ValueError, TypeError):
            return None, f"关联灌装批次 ID 无效：{fill_id}"
        if not store.exists("filling_line", fid):
            return None, f"关联灌装批次 {fid} 不存在或已被撤回"
        text = str(spec_text or "").strip()
        if not text:
            return None, "规格原文不能为空"
        if corrects_id is not None and store.find(self.MODULE, int(corrects_id)) is None:
            return None, f"被更正的凭据 {corrects_id} 不存在"

        parsed = parse_weight(text)
        rows = store.rows(self.MODULE)
        next_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        entry: dict[str, Any] = {
            "id": next_id,
            "凭据编号": f"LCRD-V2-{next_id:04d}",
            "协议版本": protocol,
            "关联灌装批次": fid,
            "规格原文": text,
            "标准克重": parsed.canonical,
            "克重克数": parsed.grams,
            "克重键": parsed.weight_key,
            "审核状态": CREDENTIAL_REVIEWING,
            "当前印签资格": False,
            "已印旧版": bool(printed_legacy),
            "班次": shift,
            "更正自凭据": corrects_id,
            "产品名称": product_name,
            "配料表": ingredients,
            "登记编号": f"LCRD-{next_id:04d}",
            "负责人": "标签审核-陈工",
            "生效版本": "V2.0",
            "备注说明": remark or parsed.reason,
            # 通用骨架字段。
            "status": CREDENTIAL_REVIEWING,
            "pending": True,
            "abnormal": parsed.status == "待核",
        }
        rows.append(entry)
        return entry, "标签规格凭据已登记，进入审核"

    def approve_credential(self, credential_id: int) -> tuple[dict[str, Any] | None, str]:
        """审核通过凭据。待核（无单位）规格在补齐克重结论前不得通过。"""
        entry = store.find(self.MODULE, credential_id)
        if entry is None:
            return None, f"凭据 {credential_id} 不存在"
        if entry["审核状态"] == CREDENTIAL_WITHDRAWN:
            return None, f"凭据 {credential_id} 已撤回，不能审核"
        if entry["审核状态"] == CREDENTIAL_VERIFIED:
            return entry, "凭据已审核通过，无需重复审核"
        if entry.get("克重克数") is None:
            return None, (
                f"凭据 {credential_id} 的规格「{entry.get('规格原文')}」无法判定单位，"
                "须先在迁移记录中人工核定克重后再审核"
            )
        entry["审核状态"] = CREDENTIAL_VERIFIED
        entry["status"] = CREDENTIAL_VERIFIED
        entry["pending"] = False
        entry["备注说明"] = (entry.get("备注说明") or "") + "；标签审核已按克重协议V2通过"
        return entry, "凭据审核通过，成为可用标签规格凭据"

    # ---------------------------------------------------------- 唯一印签资格
    def grant_print_qualification(
        self, credential_id: int, *, shift: str = "", force: bool = False,
    ) -> tuple[dict[str, Any] | None, str]:
        """把当前印签资格发给凭据。

        规则：
        - 凭据必须已审核通过，且克重明确；
        - 同一灌装批次同一实际克重只能有一份当前印签资格（0.5kg/500g 同键）；
        - ``force`` 用于换版：收回同规格旧资格再发新资格，同一时刻仍只有一份；
        - 已印旧版标签（``已印旧版=True``）按原样核对，不参与资格争抢。
        """
        entry = store.find(self.MODULE, credential_id)
        if entry is None:
            return None, f"凭据 {credential_id} 不存在"
        if entry.get("已印旧版"):
            return None, f"凭据 {credential_id} 是已印出的旧版标签，按原样核对，不申领新印签资格"
        if entry["审核状态"] != CREDENTIAL_VERIFIED:
            return None, f"凭据 {credential_id} 尚未审核通过，不能签发印签资格"
        grams = entry.get("克重克数")
        if grams is None:
            return None, f"凭据 {credential_id} 克重待核，不能签发印签资格"

        holder = self.current_qualification(entry["关联灌装批次"], int(grams))
        if holder is not None and int(holder["id"]) != credential_id:
            if not force:
                return None, (
                    f"灌装批次 {entry['关联灌装批次']} 的 {entry['标准克重']} 已由凭据 "
                    f"{holder['凭据编号']} 持有当前印签资格，同一实际规格不能重复领签"
                )
            holder["当前印签资格"] = False
            holder["备注说明"] = (holder.get("备注说明") or "") + "；印签资格已被换版收回"
        entry["当前印签资格"] = True
        if shift:
            entry["班次"] = shift
        entry["备注说明"] = (entry.get("备注说明") or "") + f"；{shift or '当班'}印签资格已签发"
        return entry, "当前印签资格已签发"

    def revoke_print_qualification(self, credential_id: int) -> tuple[dict[str, Any] | None, str]:
        """收回印签资格（撤回凭据时联动），未办成的班次可随后按实际规格重新签印。"""
        entry = store.find(self.MODULE, credential_id)
        if entry is None:
            return None, f"凭据 {credential_id} 不存在"
        if not entry.get("当前印签资格"):
            return None, f"凭据 {credential_id} 未持有当前印签资格"
        entry["当前印签资格"] = False
        return entry, "印签资格已收回，可按当前实际规格重新签印"

    def mark_legacy_printed(self, credential_id: int) -> tuple[dict[str, Any] | None, str]:
        """把凭据标记为已印旧版：旧标签仍按原样核对、随成品发运。"""
        entry = store.find(self.MODULE, credential_id)
        if entry is None:
            return None, f"凭据 {credential_id} 不存在"
        entry["已印旧版"] = True
        entry["当前印签资格"] = False
        entry["备注说明"] = (entry.get("备注说明") or "") + "；已印旧版标签，按原样核对并发运"
        return entry, "已登记为已印旧版标签"

    def verify_against_actual(self, credential_id: int) -> dict[str, Any]:
        """按凭据核对实物：旧版按原称量与对外标签原样核对，新版按 V2 标准克重核对。"""
        entry = store.find(self.MODULE, credential_id)
        if entry is None:
            return {"ok": False, "message": f"凭据 {credential_id} 不存在"}
        if entry.get("已印旧版"):
            return {
                "ok": True,
                "mode": "旧版原样核对",
                "message": f"凭据 {entry['凭据编号']} 为已印旧版，按原称量与对外标签原样核对",
                "规格原文": entry.get("规格原文"),
                "标准克重": entry.get("标准克重"),
            }
        if entry.get("克重克数") is None:
            return {
                "ok": False,
                "mode": "V2克重核对",
                "message": "规格单位待核，保留原文，暂不能按克重协议V2核对",
            }
        return {
            "ok": True,
            "mode": "克重协议V2核对",
            "message": f"按标准克重 {entry['标准克重']} 核对灌装实物",
            "标准克重": entry["标准克重"],
            "克重键": entry["克重键"],
        }

    # ------------------------------------------------------------------ 查询
    def current_qualification(self, fill_id: int, grams: int) -> dict[str, Any] | None:
        """某灌装批次某实际克重当前持有印签资格的凭据（唯一）。"""
        for row in store.rows(self.MODULE):
            if not row.get("当前印签资格"):
                continue
            if int(row.get("关联灌装批次") or 0) != int(fill_id):
                continue
            if same_actual_weight(row.get("克重克数"), grams):
                return row
        return None

    def printable_credentials(self, fill_id: int | None = None) -> list[dict[str, Any]]:
        """实际能印的凭据：已审核通过且持有当前印签资格。"""
        result = []
        for row in store.rows(self.MODULE):
            if not row.get("当前印签资格"):
                continue
            if row["审核状态"] != CREDENTIAL_VERIFIED:
                continue
            if fill_id is not None and int(row.get("关联灌装批次") or 0) != int(fill_id):
                continue
            result.append(row)
        return result

    def legacy_printed(self) -> list[dict[str, Any]]:
        """已经印出的旧版标签。"""
        return [row for row in store.rows(self.MODULE) if row.get("已印旧版")]

    def reviewing_for(self, fill_id: int, grams: int | None = None) -> list[dict[str, Any]]:
        """仍在审核中的方案；交接时用于核对另一张待审核方案。"""
        result = []
        for row in store.rows(self.MODULE):
            if row["审核状态"] != CREDENTIAL_REVIEWING:
                continue
            if int(row.get("关联灌装批次") or 0) != int(fill_id):
                continue
            if grams is not None and not same_actual_weight(row.get("克重克数"), grams):
                continue
            result.append(row)
        return result

    def handover_snapshot(self, fill_id: int, grams: int) -> dict[str, Any]:
        """灌装交接视图：当班印签 + 另一张仍待审核的同规格方案 + 已印旧版。"""
        holder = self.current_qualification(fill_id, grams)
        return {
            "灌装批次": fill_id,
            "标准克重": f"{grams}克",
            "当班印签凭据": holder and {
                "凭据编号": holder["凭据编号"],
                "班次": holder.get("班次"),
                "规格原文": holder.get("规格原文"),
            },
            "待审核同规格方案": [
                {"凭据编号": row["凭据编号"], "规格原文": row["规格原文"], "更正自凭据": row.get("更正自凭据")}
                for row in self.reviewing_for(fill_id, grams)
            ],
            "已印旧版标签": [
                {"凭据编号": row["凭据编号"], "规格原文": row["规格原文"]}
                for row in self.legacy_printed()
                if int(row.get("关联灌装批次") or 0) == int(fill_id)
                and same_actual_weight(row.get("克重克数"), grams)
            ],
        }

    def has_second_current_qualification(self, fill_id: int, grams: int) -> bool:
        """新同规格方案是否形成了第二份当前印签资格（正确行为下永远为 False）。"""
        count = 0
        for row in store.rows(self.MODULE):
            if not row.get("当前印签资格"):
                continue
            if int(row.get("关联灌装批次") or 0) != int(fill_id):
                continue
            if same_actual_weight(row.get("克重克数"), grams):
                count += 1
        return count > 1

    # ------------------------------------------------------------- 骨架适配
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """凭据只接受专用登记接口，避免通用登记跳过克重协议 V2 解析。"""
        return None, ["标签规格凭据请使用 /api/spec-migration/credentials 登记接口"]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        """覆盖骨架：凭据走克重协议 V2 审核状态机，撤回联动收回印签资格。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "撤回凭据":
            if entry["审核状态"] == CREDENTIAL_WITHDRAWN:
                return None, f"凭据 {entry_id} 已撤回，不能重复撤回"
            entry["当前印签资格"] = False
            entry["审核状态"] = CREDENTIAL_WITHDRAWN
            entry["status"] = CREDENTIAL_WITHDRAWN
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, "凭据已撤回，印签资格同步收回，可按当前实际规格重新签印"

        if action == "提交审核":
            if entry["审核状态"] == CREDENTIAL_WITHDRAWN:
                return None, f"凭据 {entry_id} 已撤回，不能再提交审核"
            entry["审核状态"] = CREDENTIAL_REVIEWING
            entry["status"] = CREDENTIAL_REVIEWING
            entry["pending"] = True
            return entry, "凭据已进入标签审核"

        if action == "审核通过":
            return self.approve_credential(entry_id)

        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
