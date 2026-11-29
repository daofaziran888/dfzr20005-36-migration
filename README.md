# 智慧蜂场采蜜管理平台

蜂农、采蜜队长和品控员共同管理蜂场选址、蜂群迁移与蜂蜜采收，确保每一批次蜂蜜从蜜源到灌装全程可追踪。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 蜂场选址 | `apiary_site` | 蜂场 | 地理位置、蜜源植被、通风朝向 |
| 蜂群管理 | `colony` | 蜂群 | 蜂种品系、群势框数、蜂王年龄 |
| 转场调度 | `migration` | 转场计划 | 出发蜂场、目标蜜源、转运日期 |
| 花期监测 | `floral_period` | 花期记录 | 蜜源植物、开花始日、盛花日期 |
| 病害防治 | `disease_ctrl` | 防治记录 | 病害类型、用药名称、施药剂量 |
| 蜂蜜采收 | `honey_extract` | 采收批次 | 采收日期、蜜脾数量、含水率 |
| 过滤工段 | `filter_station` | 过滤记录 | 滤网目数、过滤温度、过滤时长 |
| 浓缩工序 | `concentrate` | 浓缩记录 | 真空度设定、浓缩温度、蒸发水量 |
| 蜂蜜调配 | `blending_honey` | 调配批次 | 蜜源配比、调配日期、色泽评分 |
| 灌装产线 | `filling_line` | 灌装批次 | 瓶型规格、灌装量、封口方式 |
| 标签审核 | `label_design` | 标签方案 | 产品名称、配料表、营养成分 |
| 灌装规格迁移 | `spec_migration` | 灌装规格迁移记录 | 原始规格文本、标准克重、克重键、迁移状态 |
| 标签规格凭据 | `label_credential` | 标签规格凭据 | 规格原文、标准克重、审核状态、当前印签资格、已印旧版 |
| 质量检测 | `quality_lab` | 检测报告 | 检测项目、标准限值、实测数值 |
| 成品仓储 | `warehouse_honey` | 仓储记录 | 入库温度、入库湿度、存放区域 |
| 溯源批次 | `trace_honey` | 溯源记录 | 溯源编号、关联蜂场、关联采收 |
| 有机认证 | `cert_organic` | 认证档案 | 认证标准、审核机构、取证日期 |
| 发运交付 | `shipment_honey` | 发运单 | 收货客户、物流方式、发运日期 |
| 客诉反馈 | `customer_fb` | 客诉记录 | 客诉内容、涉及批次、处理进展 |
| 设备维护 | `equip_maint` | 维护记录 | 设备名称、保养项目、保养周期 |

## 灌装规格迁移与克重协议 V2

存量灌装规格以文本记录，迁移期把克重统一到克重协议 V2（见 `backend/app/weight.py`）：

- **等量归并**：`0.5 千克`、`0.5kg`、`500 克`、`500g±2g` 等可明确判读的写法，
  统一换算为整数克并归并到同一克重键（如 `g500`），可明确转换的存量规格按等量使用；
- **无单位待核**：裸写 `500` 这类无法判定单位的规格标为「待核」并保留原文，
  禁止猜测单位，须人工核定（`/api/spec-migration/pending/{id}/resolve`）；
- **回填幂等**：同一（灌装批次、原文）重复回填直接复用原记录；中断或配置回滚后
  用「重跑映射」只刷新解析结论，不删除记录、不动已审核凭据与已发印签资格；
- **唯一印签资格**：标签审核按迁移后的可用标签规格凭据实际签印，同一灌装批次的
  同一实际克重全局仅一份「当前印签资格」，第二份同规格申领被拒绝（换版用 `force` 收旧发新）；
- **旧版兼容**：已经批准的包装继续核对原称量和对外标签；已印旧版标签登记为
  `已印旧版`，按原样核对、随成品继续发运，不参与印签资格争抢；撤回凭据联动收回
  资格，未办成的班次可按当前实际规格重新签印。

迁移专用接口挂在 `/api/spec-migration` 前缀下：

| 接口 | 作用 |
| --- | --- |
| `POST /backfill`、`POST /backfill/from-filling-line` | 回填单条/从灌装产线批量回填规格 |
| `POST /rerun` | 中断/回滚后重跑映射（幂等，不动已审核证据） |
| `GET /pending`、`POST /pending/{id}/resolve` | 查无单位待核规格、人工核定 |
| `POST /credentials` | 登记标签规格凭据（含 V2 更正方案、已印旧版） |
| `POST /credentials/{id}/approve` | 按克重协议 V2 审核通过 |
| `POST /credentials/{id}/print-qualification` | 签发/换版当前印签资格 |
| `POST /credentials/{id}/revoke-print`、`/legacy-printed`、`/verify` | 收回资格、登记旧版、按凭据核对实物 |
| `GET /printable`、`/legacy-printed`、`/handover` | 查实际能印、已印旧版、两班交接视图 |

两张新表仍可通过通用资源路由 `/api/spec_migration`、`/api/label_credential`
查询和导出，但登记只接受上述专用接口（通用登记会被拒绝），动作仍走
`/{module}/{id}/actions`。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，负责各模块的业务逻辑。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
