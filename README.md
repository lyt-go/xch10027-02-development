# 海洋环境监测数据分析系统

海洋学家、监测工程师和数据分析师共同管理海洋监测站点，记录水质与生物多样性数据，分析生态环境变化趋势后按监测周期编制评估报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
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
| 站点登记 | `station_register` | 监测站点 | 站点编号、站点名称、所属海域 |
| 水质监测 | `water_quality` | 水质数据 | 监测站点、水温读数、盐度读数 |
| 浮游生物调查 | `plankton_survey` | 浮游生物记录 | 调查站点、网具型号、采样深度 |
| 底栖生物调查 | `benthos_survey` | 底栖生物记录 | 调查站点、底质类型、采样工具 |
| 沉积物分析 | `sediment_analysis` | 沉积物样品 | 采样站点、采样深度、粒度组成 |
| 营养盐监测 | `nutrient_monitor` | 营养盐数据 | 监测站点、硝酸盐浓度、磷酸盐浓度 |
| 赤潮预警 | `red_tide_alert` | 赤潮记录 | 发生海域、优势藻种、藻密度 |
| 海气观测 | `meteorological_obs` | 气象数据 | 观测站点、风速读数、风向数据 |
| 海流测量 | `current_measure` | 海流数据 | 测量站点、流速数据、流向数据 |
| 生物多样性评估 | `biodiversity_index` | 评估记录 | 评估区域、Shannon指数、Simpson指数 |
| 污染源排查 | `pollution_source` | 排查记录 | 排查区域、污染类型、疑似来源 |
| 栖息地制图 | `habitat_map` | 栖息地图层 | 图层名称、覆盖海域、底质类型 |
| 设备部署 | `equipment_deploy` | 设备记录 | 设备编号、设备类型、部署站点 |
| 数据校准 | `data_calibration` | 校准记录 | 仪器编号、校准项目、标准值 |
| 调查航次 | `research_voyage` | 航次档案 | 航次编号、调查海域、起止日期 |
| 模型模拟 | `model_simulation` | 模拟记录 | 模拟主题、模型类型、输入参数 |
| 评价报告 | `assessment_report` | 报告档案 | 报告标题、监测周期、评价海域 |
| 协作单位 | `cooperation_unit` | 协作档案 | 单位名称、协作内容、协作周期 |

## 成对营养盐判据 → 赤潮跟进单

营养盐监测的一组氮磷化验可直接进入赤潮复查，链路落在 `nutrient_monitor` 与 `red_tide_alert` 之间，
专用接口由 `app/routers/followup.py` 提供（注册顺序先于通用资源路由），领域逻辑在
`app/services/nutrient_pair.py` 与 `app/services/red_tide_followup.py`。

业务硬规则：

- **同站同次配对**：硝酸盐与磷酸盐必须来自同一站点、同一采样组/采样时间的同一条化验记录；
  引擎只按站点 + 采样组筛选，绝不跨站补值（邻站的磷不能补齐本站的氮）。
- **缺项不置零**：任一浓度缺失/未出（空值、`待测`、`—` 等）时判据为 `待补化验`，
  跟进单以 `待补件` 状态继续办理；缺值不参与氮磷比计算。
- **更正留痕、原判据冻结**：实验室通过更正接口订正浓度时，旧值写入化验记录的 `corrections`；
  提交跟进单时同时冻结 `original_criterion`（申请时原判据）与 `current_criterion`（更正后当前判据），
  值班员事后仍能从前一次申请查回原判据。
- **一申请一复查**：`rt_reviews.followup_id` 带唯一约束，受理时建立唯一复查单；
  复查失败后重试只在同一笔复查上累加尝试历史，不会产生第二笔复查。
- **上报引用核对**：赤潮上报入口 `POST /api/red-tide-followups/{id}/report` 必须引用跟进单，
  服务端核对跟进单采用的化验号（如 `NUT-0006`）与本次有效复查范围（同站、同组、同次采样、复查通过），
  通过后生成 `red_tide_alert` 记录并置为 `已上报`，回写跟进单号/复查单号/化验号/复查范围。

主要接口：

| 方法与路径 | 作用 |
| --- | --- |
| `GET /api/nutrient-criteria/groups?station=st_42&line=20` | 赤潮页判据看板：各组配对判定 + 最新跟进单 |
| `GET /api/nutrient-criteria/evaluate?station=&group=&line=20&original=false` | 单组成对判据（`original=true` 按更正历史回溯原判据） |
| `POST /api/nutrient-criteria/assays` | 录入一组氮磷化验（允许缺一项，缺项走待补） |
| `POST /api/nutrient-criteria/assays/{id}/correct` | 实验室更正浓度并留痕 |
| `POST /api/nutrient_monitor/{id}/corrections`、`PATCH/PUT /api/nutrient_monitor/{id}` | 通用更正/更新入口（浓度改动同样留痕） |
| `GET/POST /api/red-tide-followups` | 跟进单清单 / 提交原跟进申请 |
| `GET /api/red-tide-followups/{id}` | 跟进单详情（含原判据、当前判据、复查、时间线） |
| `POST /api/red-tide-followups/{id}/actions` | `受理`/`驳回`/`补全化验`/`执行复查`/`复查失败`/`重试复查` |
| `POST /api/red-tide-followups/{id}/report` | 引用跟进单办理赤潮上报（含引用核对） |

前端入口：赤潮预警页（`/red_tide_alert`）的「成对营养盐判据 · 赤潮跟进单」面板，
以及营养盐监测页（`/nutrient_monitor`）的「化验录入与更正」面板。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
