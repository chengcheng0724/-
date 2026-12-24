# 企业内部 AI 知识与协同问答平台（Enterprise AI Knowledge Assistant）

一套面向企业内部落地的 **双层权限 RAG 智能问答与运维管理平台**，深度集成 **钉钉免登（SSO）+ Dify 编排引擎 + 确定性规则试算 + 自助文档入库与查重 + 随现实时间渐变的「江城六时」动态前端**，支持本地 Mock 零依赖调试与 Docker / 1Panel 生产部署。

> **隐私与合规说明**：本公开仓库为脱敏工程源码版，已完整排除企业真实内部制度原文、扫描件、运行数据库、服务器地址、人员名单与全部密钥配置；如需开箱体验，可直接使用 `data/kb_v1_sample/sample_policy.md` 启动本地 Mock 模式。

---

## 核心特性

### 1. 企业级身份认证与双层知识隔离
- **钉钉免登 + 实时离职熔断**：基于钉钉企业内部应用 `auth_code` 换取员工身份与部门，签发短期 HMAC Token；每次请求校验在职状态，离职或移出通讯录即时返回 `403`。
- **双库隔离与越权拦截**：
  - **V1 全员行政制度库**（全员可见）：考勤、休假、加班、奖惩、补充新规等。
  - **V2 售后维保与工程运维库**（按部门白名单授权）：设备手册、故障报警码、现场 SOP；未授权部门调用后端强制拦截并写入审计日志。

### 2. 防幻觉溯源 + 确定性规则引擎
- **RAG 检索与原文溯源**：对接 Dify Chatflow / 知识库检索，回答附带精确条款编号、原文摘录与扫描原件页码查看（支持版本基线指纹校验 `approved_version.json`，远端与本地不一致时自动熔断旧版试算防误导）。
- **确定性公式试算引擎**：考勤扣款、年假天数、加班费核算不交由大模型“心算”，而是由独立 Python 规则引擎精确计算，并内嵌快捷试算表单、文书起草与钉钉 OA 审批直达卡片。

### 3. 全链路可视化运维管理后台
内置 6 大运维页签（零代码在线维护，即时生效）：
- **员工反馈**：支持「回答准确 / 内容有误一键纠错」，顶部统计卡一键筛选「待处理 / 已解决 / 标记准确 / 累计反馈」，支持工单闭环与 CSV 导出（含防表格公式注入与敏感信息脱敏）。
- **审计记录 & 热点与盲区**：统计每日提问趋势、高频问题、知识盲区与越权拦截，支持 CSV 导出。
- **知识库总览**：实时核对本地与远端 Dify 切片就绪进度，支持一键「核验并重载版本基线」与安全删除（远端同步清理 + 本地 `.archived/` 归档防误删 + 核心底稿保护锁）。
- **智能文档入库（AI 分类 + 双层查重 + 逐段舍弃）**：
  - 支持 `.docx`、`.xlsx`、`.pptx`、`.md`、`.txt` 及文字版 `.pdf`（自动拦截纯图片扫描件）；
  - 上传后自动调用 Dify 分类工作流判断文档类型与目标库，并执行**本地 5-gram 文本查重 + 远端 Dify 向量语义查重**；
  - 支持逐段勾选舍弃重复/相似内容、数值修订保护提醒、异名替换旧文档与「新规优先」生效日期标注。
- **系统配置**：在线维护全局公告横幅、首页常见问题、通讯录检索增删管理员、售后授权部门与单人限流阈值。

### 4. 「江城六时」动态时间渐变原生前端
- **纯原生零构建**：HTML5 + CSS3（CSS Variables 驱动）+ 原生 ES Modules，零外部 CDN 依赖（内置钉钉 JSAPI），专为桌面端与钉钉移动端 WebView 秒开优化。
- **随现实时间平滑过渡**：内置「江城晨曦 / 晴空江城 / 正午清风 / 午后暖阳 / 江城落日 / 月映江城（深色护眼）」6 个时段，按北京时间自动平滑过渡，并支持右上角「外观设置」手动切换或固定风景。
- **本机历史持久化**：V1 对话历史按账号 `user_id` 隔离保存在本机 `localStorage`，V2 敏感工程会话保持仅本次留存。

---

## 系统架构

```mermaid
flowchart LR
    U["员工端（钉钉 PC / 手机 WebView / 浏览器）"] --> GW["FastAPI 业务网关 (src/gateway)"]
    GW --> AUTH["钉钉免登 / Mock 身份与部门鉴权"]
    GW --> RULES["确定性规则试算 & 本地条款检索"]
    GW --> DB[("SQLite (审计/反馈/配置/入库台账)")]
    GW --> DIFY["Dify Chatflow & 知识库检索 API"]
    GW --> INGEST["智能文档解析 / AI 分类 / 语义查重引擎"]
    INGEST --> DIFY
    DIFY --> LLM["大模型 + Reranker 向量检索"]
```

---

## 目录结构

```text
.
├── src/gateway/             # FastAPI 后端网关核心源码
│   ├── app.py               # 路由入口、鉴权依赖、SSE 流式代理、管理后台 API
│   ├── auth.py              # 钉钉免登与通讯录检索、Mock 角色目录、HMAC Token
│   ├── config.py            # 环境变量加载、专题配置与 OA 审批卡片目录
│   ├── dify_proxy.py        # Dify 流式问答转发、规则引擎联动与降级兜底
│   ├── doc_ingest.py        # 多格式文档解析、AI 分类、双层查重、入库与安全删除
│   ├── kb_status.py         # 远端 Dify 索引指纹核验与版本基线热重载
│   ├── policy_rules.py      # 考勤扣款 / 年假 / 加班费确定性试算引擎
│   ├── retriever_local.py   # 本地原文条款索引与补充制度热加载
│   ├── runtime_settings.py  # 在线动态配置存储（公告/FAQ/管理员/限流）
│   ├── storage.py           # SQLite 持久化（审计脱敏、反馈工单、入库台账）
│   └── ...
├── web/                     # 纯原生前端（零构建）
│   ├── index.html           # 单页工作台骨架
│   ├── app.js               # 主交互、SSE 渲染、本地历史持久化
│   ├── client.js            # 会话隔离、Token 自动续期、钉钉免登封装
│   ├── panels.js            # 制度文库、收藏夹、6 页签运维管理后台
│   ├── tools.js             # 试算表单、文书起草、OA 审批与现场故障工具
│   ├── theme.js / theme.css # 「江城六时」现实时间渐变主题与深浅色变量体系
│   ├── styles.css / workspace.css
│   ├── scenes/              # 6 时段江城全景图与工具插画
│   └── vendor/              # 内置钉钉 JSAPI
├── deploy/                  # 部署编排与 Dify 工作流 DSL
│   ├── gateway/             # Dockerfile、docker-compose、Nginx 反代模板
│   └── dify_nodes/          # Dify Chatflow 与文档分类工作流 YAML + 规则节点
├── scripts/                 # 生产前自检、DSL 构建、每日热备份脚本
├── tests/                   # 150+ 自动化单元测试与集成测试
├── data/kb_v1_sample/       # 公开版脱敏示例制度文档
├── .env.example             # 环境变量配置模板
└── pyproject.toml           # Python 依赖声明
```

---

## 快速启动（本地 Mock 模式，无需钉钉和 Dify）

### 1. 安装依赖（Python 3.11+）
```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -e ".[dev]"
```

### 2. 准备示例制度文件
```powershell
# Windows PowerShell
New-Item -ItemType Directory -Force data\kb_v1 | Out-Null
Copy-Item data\kb_v1_sample\sample_policy.md data\kb_v1\01_武汉华兴隆管理制度汇编_V1清洗版.md
```

### 3. 启动服务
```powershell
$env:AUTH_MODE="mock"
uvicorn gateway.app:app --app-dir src --host 127.0.0.1 --port 18000
```
打开浏览器访问 `http://127.0.0.1:18000`：
- 点击左下角账号可自由切换 **普通员工 / 工程售后人员 / 已离职人员（验证实时 403 熔断） / 系统管理员**；
- 切换为 **系统管理员** 后，点击左侧「运维管理」即可完整体验反馈闭环、知识库总览与删除、智能文档入库查重与系统配置；
- 点击右上角「随时间变化」可即时预览全部 6 个时段的视觉主题与深色模式。

---

## 生产部署（Docker + 1Panel / Nginx）

1. 复制 `.env.example` 为 `.env`，填入钉钉企业应用凭证、独立 `SESSION_SECRET`（≥ 32 位）以及 Dify 应用与知识库凭证。
2. 运行生产启动前离线自检：
   ```bash
   python scripts/check_production.py
   ```
3. 使用 Docker Compose 启动网关：
   ```bash
   docker compose -f deploy/gateway/docker-compose.1panel.yml up -d --build
   ```
4. 可将 `scripts/backup_daily_linux.sh` 接入 1Panel 计划任务，实现每日凌晨 SQLite 在线热备份与知识库自动归档（默认保留近 14 天）。

---

## 自动化测试

```bash
# 前端语法检查（需 Node.js）
node --check web/app.js web/client.js web/panels.js web/tools.js web/render.js web/theme.js

# 后端全量测试
pytest -q
```
