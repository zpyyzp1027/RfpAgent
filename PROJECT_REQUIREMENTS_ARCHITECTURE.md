# RFP Agent 工程需求、技术方案与架构说明

> 基于 2026-07-03 对 `D:\AgentPrj\02RFPAgent` 当前工程代码、模板、样例数据、知识库和输出文件的静态阅读整理。
>
> 本文是从现有实现反推的项目需求与架构说明，不等同于原始 PRD。

## 1. 项目概述

`rfp-agent` 是一个面向电信运营商 RFP/RFI/Compliance Matrix 标书的自动应答系统。它把历史已答复标书导入知识库，在处理新标书时自动匹配历史 case，回填供应商响应状态和响应说明，并输出带颜色标记的 Excel、差异清单和文本报告。

项目当前同时提供两类入口：

| 入口 | 面向用户 | 主要能力 |
| --- | --- | --- |
| CLI 命令行 | 工程师、脚本/批处理场景 | 导入历史标书、自动应答新标书、查看知识库统计、解释 case、启动 Web 服务 |
| FastAPI Web UI | 售前/产品/测试工程师 | 浏览器上传 Excel、选择模板和模型、后台处理、查看进度日志、下载结果、知识库问答和 AI 聊天 |

核心业务闭环：

1. 将历史 RFP Excel 文件按运营商模板解析成标准 case。
2. 把有答复的历史 case 存入 SQLite，并把需求文本写入 ChromaDB 向量库。
3. 上传新 RFP 后按模板解析成标准 case。
4. 对每个新 case 执行多级匹配：精确 ID、模糊 ID、语义相似、深度语义参考、可选 LLM 推理。
5. 将匹配到的答复写回原 Excel 副本，并生成差异报告和文本审核报告。

## 2. 详细需求梳理

### 2.1 业务目标

系统要解决的是电信设备或通信产品团队在响应运营商标书时的重复劳动问题：

- 历史标书中大量 case 会重复出现或轻微改写，需要复用历史响应。
- 不同运营商的 Excel 表头、工作表、case 编号、响应列格式不同，需要模板化适配。
- 新标书通常包含数千条要求，需要快速找出可自动填答、需复核和全新条目。
- 对无法确定的 case，需要提供相似历史记录或让 LLM 生成初步建议，降低人工搜索成本。
- 输出必须保留原始标书格式，便于继续人工审阅和交付。

### 2.2 用户角色

| 角色 | 典型诉求 |
| --- | --- |
| 售前工程师 | 上传运营商 compliance matrix，快速获得初版答复文件 |
| 产品/技术专家 | 查看新 case、低置信度 case 和相似历史记录，做最终判断 |
| 测试/认证工程师 | 基于 case ID 或功能点查询历史支持状态 |
| 工程维护人员 | 扩展新运营商模板、导入历史数据、维护知识库 |

### 2.3 输入要求

| 输入 | 说明 |
| --- | --- |
| 历史 RFP Excel | 包含 case ID、需求描述、响应状态、响应说明等列；用于导入知识库 |
| 新 RFP Excel | 待自动填答的运营商标书 |
| YAML 模板 | 定义运营商、区域、文件格式、表头行、工作表、字段列名映射 |
| 可选 LLM 配置 | Claude 或 DeepSeek/OpenAI-compatible API 相关模型与密钥环境 |
| Web 聊天文本 | 用于 case 查询、功能支持查询或通用 RFP 问答 |

当前代码中也包含 Word 解析/写回模块，但主流程主要围绕 Excel。

### 2.4 输出要求

| 输出 | 说明 |
| --- | --- |
| `answered_*.xlsx` | 原 Excel 副本上回填响应状态和响应说明，并添加匹配元数据列 |
| `diff_*.xlsx` | 差异报告，包含可参考历史记录和真正新 case 两类工作表 |
| `report_*.txt` | 文本摘要报告，统计匹配类型、自动填答比例、需复核 case、新 case |
| Web 进度日志 | 后台任务的解析、匹配、深搜、LLM、写出阶段日志 |
| KB 统计 | 按运营商、区域、源文件统计知识库数据量 |

### 2.5 功能性需求

| 编号 | 需求 | 当前实现 |
| --- | --- | --- |
| FR-01 | 支持多运营商模板化解析 | 已实现 YAML 模板加载，支持 Verizon、Verizon FWA、AT&T、T-Mobile、GCF、PTCRB、SoftBank、EE |
| FR-02 | 支持历史标书导入知识库 | 已实现 CLI `import` 和 Web `/api/import` |
| FR-03 | 支持目录批量导入 | 已实现 CLI 目录导入，可按文件名猜测模板 |
| FR-04 | 支持 Excel 标书解析 | 已实现通用 `ExcelParser`，支持表头自动探测、多 sheet、指定 sheet |
| FR-05 | 支持特殊格式标书解析 | 已实现 `SoftBankParser`，按层级结构合成 case ID |
| FR-06 | 支持 Word 标书解析 | 模块已实现，但未完整接入 CLI/Web 主应答流程 |
| FR-07 | 支持 case ID 标准化和版本模糊匹配 | 已实现 `normalize_case_id` 与 `extract_base_id` |
| FR-08 | 支持结构化知识库 | 已实现 SQLite 存储历史 case 和索引 |
| FR-09 | 支持语义相似检索 | 已实现 ChromaDB 向量库和批量检索 |
| FR-10 | 支持多级匹配策略 | 已实现精确、模糊 ID、语义高/中、深度参考、新 case |
| FR-11 | 支持可选 LLM 推理 | 已实现 Claude 与 DeepSeek 两类引擎，支持结构化 JSON 推理 |
| FR-12 | 支持 Web 聊天问答 | 已实现流式聊天、KB stats、case 查询、能力语义查询 |
| FR-13 | 支持结果写回 Excel | 已实现状态/详情回填、颜色标记、辅助列 |
| FR-14 | 支持差异报告 | 已实现 referenced/new cases 两类 sheet |
| FR-15 | 支持文本报告 | 已实现匹配统计、新 case、复核 case 摘要 |
| FR-16 | 支持后台任务进度 | 已实现 Web 内存任务管理、状态轮询、增量日志 |
| FR-17 | 支持输出文件下载 | 已实现 Web 下载 answered/diff/report |

### 2.6 非功能性需求

| 类别 | 需求 | 当前实现情况 |
| --- | --- | --- |
| 性能 | 数千条 case 应在可接受时间内完成匹配 | 批量 SQLite 匹配 + Chroma 批量查询；日志显示 3618 条 AT&T case 约 20 秒完成含输出 |
| 可扩展性 | 新运营商格式应无需改核心代码 | 大部分 Excel 格式可通过新增 YAML 模板扩展；特殊结构仍需自定义 parser |
| 可追溯性 | 每条结果应知道匹配来源和置信度 | Excel 辅助列记录 confidence、match type、source、notes |
| 可审核性 | 低置信度和新 case 需突出显示 | 颜色标记和 diff/report 已实现 |
| 可维护性 | 模块分层清晰 | parser/kb/engine/output/web/cli 分层明确 |
| 可靠性 | LLM 不可用时主流程仍应能产出 | LLM 是可选流程，失败会记录日志并保留 new case |
| 安全性 | Web 文件上传、下载、API 访问需控制 | 当前未见鉴权、权限隔离和上传文件安全校验，适合内网/本地使用 |

## 3. 技术方案

### 3.1 技术栈

| 层 | 技术 |
| --- | --- |
| 语言与包管理 | Python 3.11，setuptools，`pyproject.toml` |
| CLI | Click，Rich |
| Web 后端 | FastAPI，Uvicorn，Pydantic，python-multipart |
| Web 前端 | 原生 HTML/CSS/JavaScript |
| Excel 处理 | openpyxl |
| Word 处理 | python-docx |
| 模板配置 | PyYAML |
| 结构化存储 | SQLite |
| 向量检索 | ChromaDB，cosine 距离 |
| LLM | Anthropic SDK，OpenAI SDK 兼容 DeepSeek |
| 测试/验证 | pytest 依赖、样例 fixture、`compileall` 编译检查 |

### 3.2 标准数据模型

核心模型在 `rfp_agent/models.py`：

| 模型 | 字段/作用 |
| --- | --- |
| `CaseRecord` | 统一表示一条 RFP case，包含 `case_id`、`requirement_text`、`operator`、`region`、`category`、`response_status`、`response_detail`、`spec_reference`、`source_file`、`row_index` |
| `MatchResult` | 表示一条新 case 的匹配结果，包含源 case、匹配到的历史 case、匹配等级、置信度、相似度、备注 |
| `MatchLevel` | 匹配等级枚举：`EXACT`、`FUZZY_ID`、`SEMANTIC_HIGH`、`SEMANTIC_MID`、`SEMANTIC_REF`、`LLM_INFERRED`、`NEW_CASE` |
| `ResponseStatus` | 响应状态枚举：Supported、Partially Supported、Not Supported、Planned、Not Applicable、Unknown |

统一模型是该项目的关键设计：不同运营商文件先被模板解析成 `CaseRecord`，后续知识库、匹配、LLM、导出都只处理标准结构。

### 3.3 模板化解析方案

模板位于 `rfp_agent/templates/*.yaml`。每个模板描述：

- 运营商名称和区域。
- 文件格式：当前主要是 `excel`。
- 表头行：`header_row`。
- 指定工作表：`sheet_name`。
- 多工作表列表：`sheets`。
- 标准字段到实际列名的映射：`case_id`、`requirement`、`response_status`、`response_detail`、`category`、`spec_reference`。

通用 Excel 解析逻辑：

1. 打开 workbook。
2. 选择模板指定 sheet 或默认第一个 sheet。
3. 自动扫描前 20 行寻找 case ID 表头，修正配置表头行。
4. 按标准字段查找实际列索引。
5. 从表头下一行开始读取非空 case ID 行。
6. 输出 `CaseRecord` 列表。

特殊处理：

- EE 模板支持多个 sheet，sheet 名可作为 category 补充。
- SoftBank 模板使用 `case_id: "__row_based__"` 触发特殊 parser，根据层级列和行号合成 case ID。
- WordParser 支持表格优先、段落正则兜底，但未完整纳入主 CLI/Web 自动应答链路。

### 3.4 知识库方案

知识库由两部分组成：

| 组件 | 存储内容 | 作用 |
| --- | --- | --- |
| SQLite `data/kb/rfp_knowledge.db` | case ID、归一化 ID、base ID、运营商、区域、分类、需求、响应、来源 | 精确查询、模糊 ID 查询、统计、可追溯历史记录 |
| ChromaDB `data/kb/chroma` | case ID 作为向量 ID、需求文本文档、运营商/区域/来源 metadata | 语义相似检索、深度搜索、聊天能力查询 |

SQLite 表 `cases` 主要字段：

- `case_id`
- `case_id_normalized`
- `case_id_base`
- `operator`
- `region`
- `category`
- `requirement_text`
- `response_status`
- `response_detail`
- `spec_reference`
- `source_file`
- `created_at`
- `updated_at`

索引：

- `idx_case_id_normalized`
- `idx_case_id_base`
- `idx_operator`
- `idx_region`

### 3.5 匹配策略

匹配引擎在 `rfp_agent/engine/matcher.py`，核心策略是多级降级：

```mermaid
flowchart TD
    A["新 RFP case"] --> B["归一化 case ID"]
    B --> C{"精确 ID 命中?"}
    C -- 是 --> C1["EXACT / confidence 1.0"]
    C -- 否 --> D{"base ID 命中版本变体?"}
    D -- 是 --> D1["FUZZY_ID / confidence 0.85"]
    D -- 否 --> E{"语义相似 >= 0.9?"}
    E -- 是 --> E1["SEMANTIC_HIGH"]
    E -- 否 --> F{"语义相似 >= 0.7?"}
    F -- 是 --> F1["SEMANTIC_MID"]
    F -- 否 --> G["NEW_CASE"]
    F1 --> H{"深度搜索可参考?"}
    G --> H
    H -- 相似度 >= 0.3 --> H1["SEMANTIC_REF"]
    H -- 否 --> I{"启用 LLM?"}
    I -- 是 --> I1["LLM_INFERRED"]
    I -- 否 --> J["保留 NEW_CASE 人工处理"]
```

ID 归一化规则：

- 去除首尾空白。
- 转大写。
- 移除所有空白。
- 将 `/`、`\`、`|` 转成 `-`。
- 合并连续 `-`。
- 去除首尾 `-`。

base ID 提取规则：

- 基于归一化 ID。
- 去除 `_V数字` 版本后缀。
- 去除 `-REV数字` 修订后缀。

置信度策略：

| 匹配等级 | 基础置信度 |
| --- | --- |
| EXACT | 1.0 |
| FUZZY_ID | 0.85 |
| SEMANTIC_HIGH | 0.7 * similarity |
| SEMANTIC_MID | 0.5 * similarity |
| SEMANTIC_REF | 0.35 * similarity |
| LLM_INFERRED | 最高 0.3 |
| NEW_CASE | 0.0 |

### 3.6 LLM 方案

LLM 模块在 `rfp_agent/engine/llm_engine.py`：

- 抽象基类：`LLMEngine`
- Claude 实现：`ClaudeLLM`
- DeepSeek/OpenAI-compatible 实现：`DeepSeekLLM`
- 工厂函数：`create_llm`

支持模型 key：

- `claude-haiku`
- `claude-sonnet`
- `claude-opus`
- `deepseek-chat`
- `deepseek-reasoner`

LLM 用于两类场景：

1. RFP 新 case 推理：给定新 case 和相似历史 case，要求模型输出 JSON，包括响应状态、响应详情、置信度、推理依据。
2. Web 聊天：用于通用 RFP 问答；同时 Web 会先尝试把知识库统计、case 查询、功能支持查询路由到本地 KB，避免不必要的 LLM 调用。

### 3.7 输出方案

Excel 输出在 `rfp_agent/output/excel_writer.py`：

- 先复制原始 Excel，保护源文件。
- 在响应状态列写入历史/推理响应状态。
- 在响应详情列写入历史/推理响应详情。
- 按匹配类型设置颜色：
  - 绿色：精确匹配。
  - 黄色：模糊 ID 或高语义匹配。
  - 粉色：中语义或 LLM 推理。
  - 橙色：深度搜索参考。
  - 红色：全新 case。
- 添加辅助列：
  - `[Agent] Confidence`
  - `[Agent] Match Type`
  - `[Agent] Source`
  - `[Agent] Notes`

差异报告：

- `Referenced from KB`：模糊、语义、深度参考等需复核记录。
- `New Cases`：未匹配到任何历史记录的真正新 case。

文本报告：

- 总 case 数。
- 各匹配等级数量和占比。
- 自动填答数量。
- 需复核数量。
- 新 case 列表。
- 最多前 20 条需复核 case。

## 4. 架构说明

### 4.1 总体架构

```mermaid
flowchart LR
    User["用户"] --> CLI["Click CLI"]
    User --> WebUI["Web UI HTML/CSS/JS"]
    WebUI --> API["FastAPI"]
    CLI --> Parser["Parser 层"]
    API --> Parser
    Parser --> Model["CaseRecord 标准模型"]
    Model --> Matcher["Matcher 匹配引擎"]
    Matcher --> SQLite["SQLite 知识库"]
    Matcher --> Chroma["ChromaDB 向量库"]
    Matcher --> LLM["Claude / DeepSeek LLM"]
    SQLite --> Importer["Importer 历史导入"]
    Chroma --> Importer
    Model --> Importer
    Matcher --> Output["Excel / Diff / Text Report"]
    API --> Task["TaskManager 后台任务"]
    Task --> Output
```

该系统是单体 Python 应用，但内部按层拆分：

- 表现层：CLI、Web UI、FastAPI API。
- 应用编排层：CLI commands、Web task runner。
- 领域层：标准模型、匹配引擎、置信度、LLM 推理。
- 基础设施层：SQLite、ChromaDB、Excel/Word IO、YAML 模板。
- 输出层：Excel/Word writer、文本 report。

### 4.2 目录结构与模块职责

```text
02RFPAgent/
  pyproject.toml                 # 包元数据、依赖、CLI 入口
  rfp_agent/
    cli.py                       # Click CLI：import/answer/kb/templates/explain/web
    config.py                    # 全局路径、匹配配置
    models.py                    # CaseRecord、MatchResult、MatchLevel
    parser/
      template_loader.py         # YAML 模板加载
      factory.py                 # 根据模板选择 Excel/Word/SoftBank 解析器
      excel_parser.py            # 通用 Excel parser + SoftBank parser
      word_parser.py             # Word parser
      normalizer.py              # case ID 归一化
    kb/
      store.py                   # SQLite 知识库
      vector_store.py            # ChromaDB 向量库
      importer.py                # 历史标书导入
    engine/
      matcher.py                 # 多级匹配引擎
      confidence.py              # 置信度计算
      llm_engine.py              # Claude / DeepSeek 推理和聊天
    services/
      answering.py               # CLI/Web 共用的自动应答流水线
    output/
      excel_writer.py            # Excel 写回与 diff
      word_writer.py             # Word 写回
      report.py                  # 文本报告
    templates/
      *.yaml                     # 运营商模板
    web/
      app.py                     # FastAPI API 和后台流程
      tasks.py                   # 内存任务管理
      static/
        index.html               # Web 页面
        app.js                   # 前端交互、轮询、聊天
        style.css                # 样式
  data/
    kb/                          # SQLite + ChromaDB 持久化知识库
    logs/                        # Web 日志
  tests/
    fixtures/                    # 样例 Excel
    create_test_data.py          # 样例数据生成脚本
  output_att/                    # 已生成的 AT&T 输出样例
  test_output/                   # 测试输出样例
```

### 4.3 CLI 架构

入口脚本在 `pyproject.toml` 中定义：

```toml
[project.scripts]
rfp-agent = "rfp_agent.cli:main"
```

主要命令：

| 命令 | 作用 |
| --- | --- |
| `rfp-agent import --file ... --template ...` | 导入单个历史 Excel |
| `rfp-agent import --dir ... --recursive` | 批量导入目录内 Excel |
| `rfp-agent answer --input ... --template ...` | 自动应答新 Excel |
| `rfp-agent kb stats` | 查看知识库统计 |
| `rfp-agent templates` | 查看可用模板 |
| `rfp-agent explain --case-id ...` | 查询某个 case 的历史记录 |
| `rfp-agent web --port 8080` | 启动 Web UI 服务 |

### 4.4 Web API 架构

FastAPI 主要接口：

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/` | 返回 Web UI 页面 |
| GET | `/api/models` | 返回可选 LLM 模型 |
| GET | `/api/templates` | 返回可用模板 |
| GET | `/api/kb/stats` | 返回知识库统计 |
| POST | `/api/import` | 上传并导入历史 Excel |
| POST | `/api/answer` | 上传新 Excel，创建后台应答任务 |
| GET | `/api/answer/{task_id}/status` | 查询任务状态和增量日志 |
| GET | `/api/answer/{task_id}/download/{file_type}` | 下载 answered/diff/report |
| POST | `/api/chat` | 流式聊天或本地 KB 查询 |

后台任务状态：

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> parsing
    parsing --> matching
    matching --> deep_search
    deep_search --> llm_inference
    deep_search --> writing
    llm_inference --> writing
    writing --> completed
    parsing --> failed
    matching --> failed
    deep_search --> failed
    llm_inference --> failed
    writing --> failed
```

### 4.5 自动应答数据流

```mermaid
sequenceDiagram
    participant U as 用户
    participant API as FastAPI/CLI
    participant P as Parser
    participant M as Matcher
    participant DB as SQLite
    participant V as ChromaDB
    participant L as LLM
    participant O as Output Writer

    U->>API: 上传/指定新 RFP 和模板
    API->>P: 按模板解析 Excel
    P-->>API: CaseRecord 列表
    API->>M: match_batch(cases)
    M->>DB: 精确 ID / base ID 查询
    M->>V: 对未命中 case 批量语义检索
    M-->>API: 初步 MatchResult 列表
    API->>V: 深度搜索低置信/新 case
    API->>L: 可选，对仍为 NEW_CASE 的记录生成建议
    API->>O: 写 answered Excel、diff Excel、文本 report
    O-->>U: 输出文件下载/保存
```

## 5. 已实现功能点清单

### 5.1 模板与解析

- 已内置 8 个模板：`att`、`ee`、`gcf`、`ptcrb`、`softbank`、`tmo`、`verizon`、`verizon_fwa`。
- 支持 YAML 配置运营商、区域、表头行、工作表、字段列名。
- 支持 Excel 表头自动检测。
- 支持单 sheet、指定 sheet、多 sheet。
- 支持 SoftBank 层级式 Excel，自生成 case ID。
- 支持 Word 表格和段落解析模块。

### 5.2 知识库

- SQLite 自动建表和索引。
- 支持插入单条、批量插入。
- 支持按 normalized ID 精确查询。
- 支持按 base ID 模糊查询版本变体。
- 支持按运营商查询。
- 支持按来源文件跳过重复导入或替换导入。
- 支持删除同来源历史记录。
- 支持按运营商、区域、来源文件统计。
- ChromaDB 支持单条和批量 upsert。
- 支持单条语义检索和批量语义检索。

### 5.3 匹配与推理

- 精确 case ID 自动填答。
- 版本后缀变体模糊匹配。
- 语义相似度匹配。
- 对未命中或中置信记录进行深度搜索，给出参考历史答案。
- 对新 case 可选启用 LLM 推理。
- 支持 Claude 和 DeepSeek 模型选择。
- 支持聊天流式输出。
- 支持置信度标签：AUTO、HIGH、REVIEW、LOW、NEW。

### 5.4 输出与报告

- 复制原 Excel 后写回，避免覆盖源文件。
- 自动填充响应状态和响应详情。
- 按匹配类型进行颜色标记。
- 新 case 整行红色突出。
- 添加 agent 辅助列。
- 生成 diff Excel：
  - `Referenced from KB`
  - `New Cases`
- 生成文本审核报告。
- Word 写回模块已实现基础表格写回。

### 5.5 CLI

- 历史文件导入。
- 历史目录批量导入。
- 新文件自动应答。
- 知识库统计。
- 模板列表。
- case 解释查询。
- 启动 Web 服务。
- 支持 `--min-confidence` 控制最低自动填充阈值。
- 支持 `--use-llm` 对新 case 启用 LLM。

### 5.6 Web UI

- 首页聊天式界面。
- 模型下拉选择。
- 模板下拉选择。
- LLM 推理开关。
- Excel 文件选择和拖拽上传。
- 自动猜测模板。
- 后台任务创建。
- 任务阶段进度显示。
- 增量处理日志展示。
- 输出文件下载按钮。
- KB 统计弹窗。
- 文本聊天。
- 本地知识库优先处理：
  - KB 统计问题。
  - case ID 查询。
  - eSIM、VoLTE、5G、MIMO 等能力/功能语义查询。

## 6. 当前工程状态

### 6.1 当前知识库数据

本地 `data/kb/rfp_knowledge.db` 当前包含 5049 条 case。

| 维度 | 统计 |
| --- | --- |
| 按运营商 | AT&T 3713，EE 721，Verizon 340，SoftBank 275 |
| 按区域 | NA 4053，EU 721，JP 275 |
| 主要来源文件 | AT&T compliance matrix 3713 条、EE 721 条、Verizon FWA 330 条、SoftBank 275 条、Verizon 样例 10 条 |

### 6.2 已生成输出样例

| 目录 | 文件 |
| --- | --- |
| `test_output/` | `answered_new_verizon_2025.xlsx`、`report_new_verizon_2025.txt` |
| `output_att/` | `answered_13289_Compliance_Matrix 3.xlsx`、`diff_13289_Compliance_Matrix 3.xlsx`、`report_13289_Compliance_Matrix 3.txt` |

AT&T 样例报告显示：

- 输入 3618 条 case。
- 精确匹配 3521 条，占 97.3%。
- 深度参考 94 条，占 2.6%。
- 新 case 3 条，占 0.1%。
- 自动填答 3521 条，需复核 97 条。

Verizon 样例报告显示：

- 输入 8 条 case。
- 精确匹配 4 条。
- 模糊 ID 匹配 1 条。
- 新 case 3 条。

### 6.3 验证情况

已执行的本地检查：

- `python -m compileall -q rfp_agent tests` 通过。
- `python -m rfp_agent.cli templates` 可列出全部模板。
- 直接查询 SQLite 可读取当前知识库统计。

未发现完整 pytest 测试用例；`tests/create_test_data.py` 主要用于生成样例 Excel fixture。

## 7. 主要限制与风险

| 风险/限制 | 说明 | 建议 |
| --- | --- | --- |
| Word 主流程未完整接入 | `WordParser` 和 `WordWriter` 存在，但 CLI/Web 自动应答主要使用 Excel parser/writer | 如需要 Word RFP，应补齐 CLI/Web 分支和模板验证 |
| CLI SoftBank answer 可能不完整 | Web answer 对 SoftBank 使用特殊 parser，CLI answer 当前直接用 `ExcelParser` | CLI answer 应复用 Web 中的 parser 选择逻辑 |
| 向量库 ID 可能覆盖 | ChromaDB upsert 使用 normalized case ID；不同运营商/来源若 case ID 相同，向量文档可能互相覆盖 | 向量 ID 建议包含 operator/source，例如 `{operator}:{normalized_id}` |
| Web 任务为内存存储 | 服务重启后任务状态丢失，输出放在系统临时目录 | 生产使用建议持久化 task 和输出索引 |
| 缺少鉴权 | Web API 未见登录、权限、上传下载隔离 | 若部署到多人环境，需要增加认证、授权和文件访问控制 |
| 本地数据已纳入仓库 | 当前按项目要求提交了 `data/kb/`、`data/logs/`、`output*/`、`test_output/` 和 `.claude/` | 上传公共仓库前需确认其中不含敏感客户数据、密钥或内部响应内容 |
| LLM 依赖外部 API | API key、额度、限流会影响 LLM 聊天/推理 | 保持 LLM 可选，增加更明确的配置检查和失败统计 |
| 中文编码需核验 | 当前终端和日志中多个中文字符串显示为乱码 | 建议统一源文件 UTF-8、检查历史保存编码、修复 UI/日志文案 |
| 自动测试不足 | 只有 fixture 生成脚本，缺少 parser/matcher/output 的断言测试 | 补充单元测试和端到端样例测试 |
| 配置硬编码较多 | 阈值、目录、模型列表主要写在代码里 | 可抽到配置文件或环境变量 |
| 无知识库管理 UI | Web 仅有导入和统计，没有删除、替换、来源管理页面 | 增加 KB 管理页面和导入历史审计 |

## 8. 建议后续演进

1. 修复和统一中文编码，保证 Web UI、日志、模板注释在浏览器和终端都正常显示。
2. 抽象 parser 选择器，让 CLI/Web/import/answer 共用同一套文件类型和特殊模板判断逻辑。
3. 将 ChromaDB vector ID 改成全局唯一 ID，并在 metadata 中保留 normalized case ID。
4. 补充自动化测试：
   - 模板加载测试。
   - Excel parser 多 sheet/表头自动识别测试。
   - SoftBank parser 测试。
   - 匹配等级和置信度测试。
   - Excel writer 输出列和颜色测试。
   - Web API 基础集成测试。
5. 增加知识库管理能力：来源文件列表、重建向量、删除来源、重新导入、导入日志。
6. 增加 Web 鉴权和文件清理策略。
7. 将 LLM 配置、语义阈值、深搜阈值、输出目录、模型列表外置化。
8. 如果要面向多人或生产部署，可把任务队列改为 Redis/RQ/Celery，输出文件放到持久对象存储或共享目录。

## 9. 结论

该工程已经形成了一个可运行的 RFP 自动应答 MVP/内部工具：模板化解析、历史知识库、精确和语义匹配、可选 LLM、Excel 回填、差异报告、CLI 和 Web UI 都已具备。当前最核心的价值点是对大规模运营商 compliance matrix 的快速复用和复核分流。

从架构上看，它是一个分层清晰的 Python 单体应用，适合本地或内网使用。若要升级为生产级系统，优先应处理编码一致性、测试覆盖、Web 安全、任务持久化、知识库管理和向量 ID 唯一性问题。
