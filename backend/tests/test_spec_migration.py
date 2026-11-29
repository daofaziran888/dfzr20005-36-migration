"""灌装规格迁移与克重协议 V2 标签凭据测试。

覆盖叙事中的完整场景：
- 0.5 千克 / 500 克等量归并，裸数字 500 无单位待核并保留原文；
- 回填中断/回滚后重跑幂等，已审核证据与已发印签资格不被改写；
- 旧称量凭据已验进入标签审稿、已印旧版按原样核对并发运；
- 新 V2 更正配料说明的同规格方案在审，唯一当前印签资格不被重复申领；
- 两班交接：当班印签 + 另一张待审核方案的核对视图。
"""
from __future__ import annotations

import pytest

from app.services import service_for
from app.services.spec_migration import (
    LABEL_CREDENTIAL_MODULE,
    SPEC_MIGRATION_MODULE,
    LabelCredentialService,
    SpecMigrationService,
)
from app.store import store
from app.weight import parse_weight, weight_key


# ---------------------------------------------------------------- 纯解析协议
class TestWeightProtocolV2:
    def test_equivalent_writings_merge_to_same_key(self):
        kg = parse_weight("0.5 千克")
        g = parse_weight("500 克")
        assert kg.ok and g.ok
        assert kg.grams == g.grams == 500
        assert kg.weight_key == g.weight_key == weight_key(500)
        assert kg.canonical == "500克"

    def test_g_with_tolerance_keeps_main_weight_and_tolerance(self):
        parsed = parse_weight("500g±2g")
        assert parsed.ok
        assert parsed.grams == 500
        assert parsed.tolerance_g == 2
        assert parsed.canonical == "500克"

    def test_bare_number_without_unit_is_pending_and_keeps_raw(self):
        parsed = parse_weight("500")
        assert not parsed.ok
        assert parsed.status == "待核"
        assert parsed.grams is None and parsed.weight_key is None
        assert "500" in parsed.reason

    def test_kg_and_g_variants(self):
        assert parse_weight("1kg").grams == 1000
        assert parse_weight("0.25公斤").grams == 250
        assert parse_weight("250g圆肩玻璃瓶").grams == 250
        assert parse_weight("无数字文本").status == "待核"
        assert parse_weight("").status == "待核"


# ---------------------------------------------------------------- 迁移主叙事
@pytest.fixture()
def fill_id() -> int:
    """每个用例使用独立灌装批次，避免与种子数据的批次 1/2 串扰。"""
    fill_svc = service_for("filling_line")
    entry, missing = fill_svc.create_entry({
        "瓶型规格": "0.5 千克六角玻璃瓶", "灌装量": "500g±2g",
        "封口方式": "旋盖", "关联调配批次": 1,
    })
    assert entry is not None, missing
    fill_svc.run_action(entry["id"], "提交确认")
    fill_svc.run_action(entry["id"], "确认灌装")
    return int(entry["id"])


@pytest.fixture()
def migration() -> SpecMigrationService:
    return service_for(SPEC_MIGRATION_MODULE)  # type: ignore[return-value]


@pytest.fixture()
def credentials() -> LabelCredentialService:
    return service_for(LABEL_CREDENTIAL_MODULE)  # type: ignore[return-value]


class TestMigrationNarrative:
    @pytest.fixture()
    def fill_id(self) -> int:
        """每个用例使用独立灌装批次，避免与种子数据的批次 1/2 串扰。"""
        fill_svc = service_for("filling_line")
        entry, missing = fill_svc.create_entry({
            "瓶型规格": "0.5 千克六角玻璃瓶", "灌装量": "500g±2g",
            "封口方式": "旋盖", "关联调配批次": 1,
        })
        assert entry is not None, missing
        fill_svc.run_action(entry["id"], "提交确认")
        fill_svc.run_action(entry["id"], "确认灌装")
        return int(entry["id"])

    @pytest.fixture()
    def migration(self) -> SpecMigrationService:
        return service_for(SPEC_MIGRATION_MODULE)  # type: ignore[return-value]

    @pytest.fixture()
    def credentials(self) -> LabelCredentialService:
        return service_for(LABEL_CREDENTIAL_MODULE)  # type: ignore[return-value]

    def test_backfill_equivalent_specs_and_pending_unitless(
        self, fill_id: int, migration: SpecMigrationService,
    ):
        # 带着正在审核的 0.5 千克方案，回填 500 克与无单位 500。
        kg_row, created_kg = migration.backfill_spec("0.5 千克", fill_id, source="在审方案")
        g_row, created_g = migration.backfill_spec("500 克", fill_id, source="存量文本")
        bare_row, created_bare = migration.backfill_spec("500", fill_id, source="存量文本")
        assert created_kg and created_g and created_bare

        # 可明确转换的存量规格按等量使用：两条写法归并到同一实际克重。
        assert kg_row["迁移状态"] == g_row["迁移状态"] == "已迁移"
        assert kg_row["克重键"] == g_row["克重键"] == "g500"
        assert kg_row["克重克数"] == g_row["克重克数"] == 500

        # 无法判定单位的标为待核且保留原文。
        assert bare_row["迁移状态"] == "待核"
        assert bare_row["原始规格文本"] == "500"
        assert bare_row["标准克重"] is None
        pending_texts = [row["原始规格文本"] for row in migration.pending_specs()
                         if row["关联灌装批次"] == fill_id]
        assert "500" in pending_texts

        # 人工核定后进入同一克重键。
        resolved, msg = migration.resolve_pending(int(bare_row["id"]), 500)
        assert resolved is not None, msg
        assert resolved["克重键"] == "g500"
        assert migration.rerun_mapping()["refreshed"] >= 3

    def test_backfill_is_idempotent_across_interrupt_and_rollback(
        self, fill_id: int, migration: SpecMigrationService,
    ):
        first, created_first = migration.backfill_spec("500 克", fill_id)
        second, created_second = migration.backfill_spec("500 克", fill_id)
        assert created_first and not created_second
        assert first["id"] == second["id"]

        before = len(store.rows(SPEC_MIGRATION_MODULE))
        # 模拟中断后配置回滚、重新跑映射：行数不增长，已迁移结论保持稳定。
        stats = migration.rerun_mapping()
        assert stats["refreshed"] == before
        assert len(store.rows(SPEC_MIGRATION_MODULE)) == before
        again, created_again = migration.backfill_spec("500 克", fill_id)
        assert not created_again and again["id"] == first["id"]

    def test_full_two_shift_print_qualification_story(
        self,
        fill_id: int,
        migration: SpecMigrationService,
        credentials: LabelCredentialService,
    ):
        # 回填三种写法。
        migration.backfill_spec("0.5 千克", fill_id, source="在审V2方案")
        migration.backfill_spec("500 克", fill_id, source="存量文本")
        migration.backfill_spec("500", fill_id, source="存量文本")

        # 旧称量凭据已验并进入标签审稿，且已经印出旧版标签，仍在发运。
        legacy, msg = credentials.register_credential(
            fill_id=fill_id, spec_text="500 克",
            product_name="太行山洋槐蜂蜜", ingredients="洋槐蜂蜜（100%）",
            protocol="旧称量协议V1", shift="白班", remark="已批准包装，原称量核对",
            printed_legacy=True,
        )
        assert legacy is not None, msg
        approved, msg = credentials.approve_credential(int(legacy["id"]))
        assert approved is not None, msg
        # 已印旧版按原样核对，不能再申领新的当前印签资格。
        blocked, block_msg = credentials.grant_print_qualification(int(legacy["id"]), shift="白班")
        assert blocked is None and "旧版" in block_msg
        verify = credentials.verify_against_actual(int(legacy["id"]))
        assert verify["ok"] and verify["mode"] == "旧版原样核对"
        assert any(int(row["id"]) == int(legacy["id"]) for row in credentials.legacy_printed())

        # 新 V2 更正配料说明的同规格方案（0.5 千克写法），先进入在审。
        v2_corrected, msg = credentials.register_credential(
            fill_id=fill_id, spec_text="0.5 千克",
            product_name="太行山洋槐蜂蜜", ingredients="洋槐蜂蜜（100%，更正配料说明）",
            shift="夜班", corrects_id=int(legacy["id"]), remark="V2 更正配料说明",
        )
        assert v2_corrected is not None, msg
        # 在审方案不能直接领印签资格。
        blocked, block_msg = credentials.grant_print_qualification(int(v2_corrected["id"]))
        assert blocked is None and "尚未审核通过" in block_msg

        # 中途按两张方案办理当班印签：先让 V2 方案审核通过，白班据此领走唯一资格。
        credentials.approve_credential(int(v2_corrected["id"]))
        holder, msg = credentials.grant_print_qualification(int(v2_corrected["id"]), shift="白班")
        assert holder is not None, msg
        assert holder["当前印签资格"] is True

        # 实际能印的只有这一份；旧版标签不占资格、在审方案也不在可印列表。
        printable = credentials.printable_credentials(fill_id)
        assert len(printable) == 1
        assert int(printable[0]["id"]) == int(v2_corrected["id"])

        # 再尝试给同规格（克重键同为 g500）的第二张已验凭据发资格，必须被拒绝。
        second, _ = credentials.register_credential(
            fill_id=fill_id, spec_text="500 克",
            product_name="太行山洋槐蜂蜜", ingredients="洋槐蜂蜜（100%，另一版）",
            shift="夜班",
        )
        credentials.approve_credential(int(second["id"]))
        blocked, block_msg = credentials.grant_print_qualification(int(second["id"]), shift="夜班")
        assert blocked is None and "不能重复领签" in block_msg
        # 同一实际规格没有第二份当前印签资格。
        assert credentials.has_second_current_qualification(fill_id, 500) is False
        assert len(credentials.printable_credentials(fill_id)) == 1

        # 停下并重跑映射：资格与已审核证据原样保留。
        migration.rerun_mapping()
        assert credentials.current_qualification(fill_id, 500)["id"] == v2_corrected["id"]

        # 交接视图：当班印签 + 另一张仍待审核的同规格方案。
        reviewing, _ = credentials.register_credential(
            fill_id=fill_id, spec_text="0.5千克",
            product_name="太行山洋槐蜂蜜", ingredients="洋槐蜂蜜（100%，待审稿）",
            shift="夜班",
        )
        snapshot = credentials.handover_snapshot(fill_id, 500)
        assert snapshot["当班印签凭据"]["凭据编号"] == v2_corrected["凭据编号"]
        reviewing_ids = [item["凭据编号"] for item in snapshot["待审核同规格方案"]]
        assert reviewing["凭据编号"] in reviewing_ids
        legacy_ids = [item["凭据编号"] for item in snapshot["已印旧版标签"]]
        assert legacy["凭据编号"] in legacy_ids
        assert credentials.has_second_current_qualification(fill_id, 500) is False

    def test_force_replace_keeps_single_qualification(
        self,
        fill_id: int,
        credentials: LabelCredentialService,
    ):
        first, _ = credentials.register_credential(
            fill_id=fill_id, spec_text="500 克",
            product_name="蜜", ingredients="蜂蜜",
        )
        second, _ = credentials.register_credential(
            fill_id=fill_id, spec_text="0.5 千克",
            product_name="蜜", ingredients="蜂蜜（换版）",
        )
        credentials.approve_credential(int(first["id"]))
        credentials.approve_credential(int(second["id"]))
        credentials.grant_print_qualification(int(first["id"]), shift="白班")

        # 换版：force 收回旧资格再发新资格，同一时刻仍只有一份。
        replaced, msg = credentials.grant_print_qualification(
            int(second["id"]), shift="夜班", force=True)
        assert replaced is not None, msg
        assert credentials.current_qualification(fill_id, 500)["id"] == second["id"]
        assert len(credentials.printable_credentials(fill_id)) == 1
        assert store.find(LABEL_CREDENTIAL_MODULE, int(first["id"]))["当前印签资格"] is False

    def test_unitless_credential_blocked_until_resolved(
        self,
        fill_id: int,
        migration: SpecMigrationService,
        credentials: LabelCredentialService,
    ):
        row, _ = migration.backfill_spec("500", fill_id)
        cred, _ = credentials.register_credential(
            fill_id=fill_id, spec_text="500",
            product_name="蜜", ingredients="蜂蜜",
        )
        # 无单位凭据审核被阻止。
        blocked, msg = credentials.approve_credential(int(cred["id"]))
        assert blocked is None and "人工核定" in msg

        # 核定迁移记录后，凭据本身仍需补齐克重结论：重新登记/解析后可审核。
        migration.resolve_pending(int(row["id"]), 500)
        fixed, _ = credentials.register_credential(
            fill_id=fill_id, spec_text="500克",
            product_name="蜜", ingredients="蜂蜜",
        )
        approved, msg = credentials.approve_credential(int(fixed["id"]))
        assert approved is not None, msg
        holder, msg = credentials.grant_print_qualification(int(fixed["id"]), shift="白班")
        assert holder is not None, msg

    def test_revoke_allows_reprint_against_actual_spec(
        self,
        fill_id: int,
        credentials: LabelCredentialService,
    ):
        cred, _ = credentials.register_credential(
            fill_id=fill_id, spec_text="500克",
            product_name="蜜", ingredients="蜂蜜",
        )
        credentials.approve_credential(int(cred["id"]))
        credentials.grant_print_qualification(int(cred["id"]), shift="白班")
        # 撤回联动收回资格。
        withdrawn, msg = credentials.run_action(int(cred["id"]), "撤回凭据")
        assert withdrawn is not None, msg
        assert withdrawn["当前印签资格"] is False
        assert credentials.current_qualification(fill_id, 500) is None

        # 未办成的仍可按当前实际规格继续签印：新方案审核后可领资格。
        replacement, _ = credentials.register_credential(
            fill_id=fill_id, spec_text="0.5 千克",
            product_name="蜜", ingredients="蜂蜜（重签）",
        )
        credentials.approve_credential(int(replacement["id"]))
        holder, msg = credentials.grant_print_qualification(int(replacement["id"]), shift="夜班")
        assert holder is not None, msg
        assert credentials.current_qualification(fill_id, 500)["id"] == replacement["id"]


class TestGenericResourceGuardrails:
    """两张新表通过通用资源路由访问时的护栏。"""

    def test_generic_create_rejected_for_new_tables(self):
        migration = service_for(SPEC_MIGRATION_MODULE)
        credentials = service_for(LABEL_CREDENTIAL_MODULE)
        entry, missing = migration.create_entry({"原始规格文本": "500 克"})
        assert entry is None and "backfill" in missing[0]
        entry, missing = credentials.create_entry({"规格原文": "500 克"})
        assert entry is None and "credentials" in missing[0]

    def test_credential_generic_action_status_machine(
        self, fill_id: int, credentials: LabelCredentialService,
    ):
        cred, _ = credentials.register_credential(
            fill_id=fill_id, spec_text="500克",
            product_name="蜜", ingredients="蜂蜜",
        )
        cid = int(cred["id"])
        # 通用动作：审核通过。
        approved, msg = credentials.run_action(cid, "审核通过")
        assert approved is not None and approved["审核状态"] == "已验"
        # 重复审核幂等。
        again, _ = credentials.run_action(cid, "审核通过")
        assert again["审核状态"] == "已验"
        # 未知动作被拒绝。
        bad, msg = credentials.run_action(cid, "不存在的动作")
        assert bad is None and "不属于" in msg
        # 撤回联动收回资格。
        credentials.grant_print_qualification(cid, shift="白班")
        withdrawn, _ = credentials.run_action(cid, "撤回凭据")
        assert withdrawn["审核状态"] == "已撤回" and withdrawn["当前印签资格"] is False
        # 撤回后不能再审核。
        bad, msg = credentials.run_action(cid, "审核通过")
        assert bad is None and "已撤回" in msg

    def test_migration_rerun_action_does_not_corrupt_rows(
        self, fill_id: int, migration: SpecMigrationService,
    ):
        row, _ = migration.backfill_spec("500", fill_id)
        result, msg = migration.run_action(int(row["id"]), "重跑映射")
        assert result is not None
        # 记录本身仍是待核，没有被骨架错误改成「待回填」。
        assert result["迁移状态"] == "待核" and result["status"] == "待核"
        bad, msg = migration.run_action(int(row["id"]), "撤回记录")
        assert bad is None and "仅支持" in msg
