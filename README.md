# DebugLoop MCP

用 Codex 和 DeepSeek Harness（DSH）接续同一个调试任务。五个标准 MCP 服务可独立运行，也可以通过一个 stdio 入口使用。首批分析器支持 OpenHarmony xDevice 报告和 hilog。

**v0.2.0** 提供 28 个工具。可以把一份报告按根因分组，分别跟踪修复、豁免和验证结果。在另一个客户端恢复任务时，可查看证据、授权范围、当前阻塞原因和下一步。

[工作流与调用示例](docs/workflows.md) · [升级与回退](docs/workflows.md#升级与回退) · [开发路线](ROADMAP.md)

本版负责记录和校验已完成的操作。GitLab、CI 和 HDC 工具保持只读，授权检查不会执行推送、刷机或回归。

## 快速开始

在 Linux 或 WSL2 中安装 [uv](https://docs.astral.sh/uv/)，使用 Python 3.10 或更高版本。

```bash
git clone https://github.com/Super-JunieR/DebugLoop-MCP.git
cd DebugLoop-MCP
uv sync --locked --all-packages
realpath .venv/bin/debugloop-mcp
```

将上一步输出的绝对路径填入客户端配置。服务由客户端启动，使用标准输入输出传输 MCP 消息。直接在终端启动时会等待协议请求。

- **Codex** 合并 [配置示例](integrations/codex/config.toml) 到 `~/.codex/config.toml`。
- **DSH** 将 [配置示例](integrations/dsh/cordis.patch.yml) 合并到目标 profile 的补丁列表，使用 DSH 自带的 MCP 客户端。
- **Windows 客户端** 可把启动命令改成 `wsl.exe`，参数设为 `["-d", "<发行版>", "--", "env", "DEBUGLOOP_DATA_ROOT=/srv/debug-reports", "/opt/DebugLoop-MCP/.venv/bin/debugloop-mcp"]`。将路径和发行版换成实际值。两个客户端应使用同一发行版和 Linux 用户。

将 `DEBUGLOOP_DATA_ROOT` 设为存放测试报告和日志的专用目录。重新加载客户端，调用 `analysis_capabilities`，应看到 `openharmony` 和支持的格式。客户端通常会为工具名加上 `mcp__debugloop__` 前缀。

## 一次跨客户端排查

假设报告和日志位于数据目录下的 `run-01/result/Example.xml` 和 `run-01/log/hilog.gz`。

1. 在 DSH 中要求用 `workflow_create` 创建任务，指定标题及源码工作区的绝对路径。记下返回的 `id` 和 `revision`。
2. 用 `report_analyze` 和 `report_failed_cases` 检查 `run-01`，再用 `log_extract` 在 `run-01/log/hilog.gz` 中搜索失败用例名。
3. 用 `workflow_note` 记录分析摘要、文件和行号、下一步，传入任务 ID 及当前版本号。
4. 打开 Codex，用 `workflow_list` 查找任务，调用 `workflow_resume` 读取记录。更新时若提示版本过期，先重读任务再合并新结论。

任务记录由调用方显式写入。分析工具也能单独使用，报告导入会保存异常用例和原因，原始文件默认只登记索引。请勿记录原始提示、完整对话和凭据。已确认的结论需附可定位的证据引用，推断或未解问题需指定下一步检查。服务检查字段是否齐全，证据内容由使用者复核。

## 服务与能力

| 独立入口 | 工具 | 用途 |
|---|---|---|
| `debugloop-workflow` | [18 个任务、证据与授权工具](docs/workflows.md) | 父子任务、阶段检查、回退、快照、跨客户端交接 |
| `debugloop-analysis` | `analysis_capabilities` · `issue_analyze` · `report_analyze` · `report_failed_cases` · `log_extract` | 整理问题描述和缺失信息，提取失败断言和日志上下文 |
| `debugloop-gitlab` | `gitlab_auth_status` · `mr_inspect` | 查询登录身份、MR 分支、提交及关联流水线 |
| `debugloop-ci` | `ci_status` | 查询指定流水线，传入完整 expected_sha 可检测过期构建 |
| `debugloop-device` | `device_list` · `device_inspect` | 列举设备，按明确序列号读取产品、型号及版本 |

统一入口为 `debugloop-mcp`。若只需单项服务，可在独立检出目录执行 `uv sync --locked --package debugloop-analysis --no-dev`，再将客户端命令换成该独立入口。对同一个虚拟环境重复执行单包同步会移除其他包。

### 配置与数据边界

| 配置 | 默认行为 |
|---|---|
| `DEBUGLOOP_STATE_DIR` | 默认 `~/.local/state/debugloop`，两个客户端需指向同一私有目录。数据库使用 SQLite WAL，请放在本地 Linux 文件系统。 |
| `DEBUGLOOP_DATA_ROOT` | 默认服务工作目录。分析路径相对于该目录，解析后的路径必须在目录内。建议显式设置，避免不同客户端工作目录不一致。 |
| `DEBUGLOOP_SNAPSHOT_MAX_BYTES` | 可选快照单文件上限，默认 10485760 字节。 |
| `DEBUGLOOP_GITLAB_HOST` | 默认未启用。设置为已在 `glab auth login` 登录的可信主机名，不带协议。项目使用数字 ID 或 namespace/project。 |

`glab` 和 `hdc` 仅在对应工具调用时需要，放入服务进程的 PATH。不要在配置示例、任务笔记或仓库中填写令牌。报告和设备输出可能含敏感信息，调用前确认当前 AI 客户端可以处理这些数据。

xDevice 优先读取 `result/*.xml`，缺少明细时读取 `summary_report.xml`。统计区分通过、失败、阻塞、跳过和未知。空模块或不可用模块会在未知项中显示。hilog 支持明文和 gzip，按字面值搜索，单页最多 100 行，每行最多显示 512 个字符。来源文件仍是完整证据。

## 扩展与验证

分析扩展包通过 Python entry point 组 `debugloop.analyzers` 注册。已安装的扩展在服务进程中执行，仅安装可信来源。参见 [接口定义](packages/debugloop-core/src/debugloop_core/analyzers.py) 和 [OpenHarmony 实现](providers/openharmony)。结果推理与修改源码由调用方负责。

```bash
uv sync --locked --all-packages
uv run --locked --all-packages pytest -q
uv run --locked --all-packages ruff check
uv run --locked --all-packages ruff format --check
uv build --all-packages --wheel
```

自动化测试使用临时数据目录，通过 MCP stdio 启动统一入口和五个独立服务。外部 GitLab 与 HDC 调用使用模拟响应，无需访问真实设备。

[开发路线](ROADMAP.md) · [MIT License](LICENSE)
