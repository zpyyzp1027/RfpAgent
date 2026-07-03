# RFP Auto-Response Agent

面向电信运营商 RFP/RFI/Compliance Matrix 标书的自动应答工具。

系统可以导入历史已答复标书，建立结构化知识库和语义向量库；处理新标书时自动匹配历史 case，回填响应状态和响应说明，并生成 Excel 结果、差异清单和文本报告。

## 主要能力

- 按运营商 YAML 模板解析 Excel 标书。
- 支持 Verizon、Verizon FWA、AT&T、T-Mobile、GCF、PTCRB、SoftBank、EE 模板。
- 将历史 case 写入 SQLite 知识库。
- 将需求文本写入 ChromaDB，用于语义检索。
- 多级匹配：精确 ID、版本模糊 ID、语义匹配、深度参考、可选 LLM 推理。
- 输出带颜色标记的答复 Excel、差异 Excel 和文本报告。
- 提供 CLI 和 FastAPI Web UI 两种入口。

## 安装

```bash
python -m pip install -e .
```

开发依赖：

```bash
python -m pip install -e ".[dev]"
```

## CLI 使用

查看模板：

```bash
rfp-agent templates
```

导入历史标书：

```bash
rfp-agent import --file path/to/history.xlsx --template verizon
```

批量导入目录：

```bash
rfp-agent import --dir path/to/files --recursive --replace
```

自动应答新标书：

```bash
rfp-agent answer --input path/to/new_rfp.xlsx --template att --output ./output
```

启用 LLM 推理：

```bash
rfp-agent answer --input path/to/new_rfp.xlsx --template att --use-llm
```

查看知识库统计：

```bash
rfp-agent kb stats
```

启动 Web UI：

```bash
rfp-agent web --host 0.0.0.0 --port 8080
```

## Web UI

启动后访问：

```text
http://localhost:8080
```

Web 页面支持：

- 上传 Excel 标书。
- 选择运营商模板。
- 选择 LLM 模型。
- 查看后台处理进度和日志。
- 下载 `answered`、`diff`、`report` 输出文件。
- 查询知识库统计、case ID 和功能支持状态。

## 目录说明

```text
rfp_agent/
  cli.py                 # CLI 入口
  config.py              # 路径和配置
  models.py              # 核心数据模型
  parser/                # Excel/Word 解析和模板加载
  kb/                    # SQLite + ChromaDB 知识库
  engine/                # 匹配、置信度、LLM 推理
  services/              # 可复用业务用例，如完整自动应答流水线
  output/                # Excel/Word 写回和报告生成
  templates/             # 运营商 YAML 模板
  web/                   # FastAPI Web 应用和静态页面
tests/
  fixtures/              # 测试样例数据
```

## 仓库数据说明

当前仓库按项目需要提交以下本地数据：

- `data/kb/`：本地 SQLite 知识库和 ChromaDB 向量库。
- `data/logs/`：运行日志。
- `output*/`、`test_output/`：生成的答复和报告文件。
- `.claude/`：本地助手配置。

这些文件可能包含客户标书内容、历史响应或本机状态；如果后续要上传到公共仓库，请先确认内容可以公开。

## 详细文档

项目需求、技术方案和架构说明见：

- `PROJECT_REQUIREMENTS_ARCHITECTURE.md`
