# DebugLoop 0.3 工作流

用 `debugloop-mcp` 可获得全部 32 个工具。只安装 `debugloop-workflow` 也能使用本文的 18 个工具和 OpenHarmony 工作流。两个客户端应使用同一个 Linux 用户、相同的工作区路径、数据目录和状态目录。

## 升级与回退

0.2 与 0.3 共用 v2 数据库。升级后重启服务即可，0.3 不重写已导入的用例。若旧报告包含新版重新分类的阻塞或跳过条目，分诊会提示基线变化。保留原任务，另建报告任务重新导入。回到 0.2 时停止客户端，切回 0.2 并重新同步依赖，保留状态与草稿目录。

以下备份迁移步骤适用于从 0.1 升级。

1. 结束旧版 MCP 进程，在新版仓库运行 `uv sync --locked --all-packages`。无需修改已有 stdio 入口。
2. 重新启动两个客户端。首次访问任务数据库时，服务在 `DEBUGLOOP_STATE_DIR` 下用 SQLite 备份接口生成 `debugloop.v1-<随机编号>.db`，再在写事务中迁移。默认目录为 `~/.local/state/debugloop`。工具发现本身不会打开数据库。
3. 用 `workflow_list` 和 `workflow_resume` 核对已有任务。ID、版本、原有笔记和文本证据保持不变。旧任务是独立调查，初始阶段为 `report`，旧笔记不充当已完成的阶段产物。
4. 迁移失败会回滚。若要回到 0.1，先停止所有客户端，保留整个 v2 状态目录。新建权限为 0700 的独立目录，复制升级前的备份并命名为 `debugloop.db`。用 0.1 的程序和新目录启动，避免混用 WAL 文件。老版本会拒绝 v2 数据库。升级后添加的任务和证据保留在 v2 目录。

## 调用约定

`run_id` 使用任务的整数 `id`。修改任务必须带最近读到的 `revision`。每次成功修改都返回新版本，冲突时先恢复任务再合并。带 `_json` 后缀的参数传 JSON 字符串，便于兼容 DSH 的输入描述限制。

| 工具 | 用法 |
|---|---|
| `workflow_create` | 默认创建独立调查。报告用 `kind=report`，子任务传父 ID 和父版本。 |
| `workflow_list` | 按 platform、stage、status、parent_id 筛选，支持 limit、offset。 |
| `workflow_status` | 查看覆盖统计、阶段产物、最近事件和用例页。按 next_case_offset 继续取用例。 |
| `workflow_resume` | 取交接信息和最近 20 条笔记。把 next_before_revision 传给 before_revision 读上一页。 |
| `workflow_note` | 记录简要结论。confirmed 需文本定位或有效证据 ID，inferred 和 unresolved 需 next_action。 |
| `workflow_import_report` | 将已有分析器的 failed、blocked、unknown 条目一次性导入新报告。 |
| `workflow_assign_cases` | 登记同一根因的用例归属，显式 reassign 可移动已有条目。 |
| `workflow_next` | 查询下一步、所需字段、阻塞原因和阶段可用动作。 |
| `workflow_guide` | 查询当前或指定阶段的产物约束、样例、已分配用例和可回退阶段。 |
| `workflow_advance` | 提交当前阶段的实际产物。source 选 manual 或 external。 |
| `workflow_backtrack` | 指定已登记阶段及 reason，从该阶段重新开始，保留原记录。 |
| `workflow_cancel` | 取消未完成任务并撤销授权。先处理未结束的子任务，再取消父任务。 |
| `evidence_register` | 记录文件位置、类型、等级和可选快照，可关联行号、用例、提交、设备和产品。 |
| `evidence_list` | 按阶段查询证据及当前可用性，支持 limit、offset。 |
| `evidence_validate` | 复核指定 evidence_id 的原件和可选快照。 |
| `authorization_grant` | 根据明确用户指令，为指定版本的任务登记动作和目标。 |
| `authorization_check` | 模拟检查一个动作，查看 allowed 和 reasons。 |
| `authorization_revoke` | 按授权 ID 和选定任务版本批量撤销，记录 reason。 |

## 从混合报告开始

以下示例假定工作区为 `/work/src`，测试报告目录为 `$DEBUGLOOP_DATA_ROOT/run-01`。所有 ID、版本和路径均为示例，实际调用取前一步结果。

| 顺序 | 工具 | 参数 |
|---|---|---|
| 1 | `workflow_create` | `{"title":"ACTS","workspace":"/work/src","kind":"report"}` |
| 2 | `workflow_import_report` | `{"run_id":1,"revision":1,"report_dir":"run-01"}` |
| 3 | `workflow_status` | `{"run_id":1}` |
| 4 | `workflow_create` | `{"title":"显示异常","workspace":"/work/src","parent_id":1,"parent_revision":2}` |
| 5 | `workflow_assign_cases` | `{"run_id":1,"revision":3,"owner_id":2,"case_ids_json":"[1,2]","child_revisions_json":"{\"2\":1}"}` |
| 6 | `workflow_next` | `{"run_id":2}` |

创建子任务后用返回的 `parent_revision` 继续操作父任务。分配以导入时生成的用例 ID 为准，同名条目可分别追踪。调整归属时传 `reassign=true`，在 `child_revisions_json` 中列出新旧所有受影响的子任务。分组变化会使相关子任务的既有阶段结果和授权失效。若有空子任务，重新分配用例或显式取消。已取消任务名下的用例也需重新分配。

父任务没有手动通过入口。每个异常条目均归属有效的已完成子任务后，报告才可收口。查看 `run.coverage` 中的 passed、waiver_ready、limited 和 remaining。已处理数不等于回归通过数。有受限结果时整份报告显示 limited，混合豁免由各项计数明示。

## 分阶段登记证据

独立调查先在 `report` 阶段提交问题描述，例如 `payload_json` 的内容为 `{"description":"切换显示模式后黑屏"}`。报告子任务从 `triage` 开始。stage 表示下一步待完成的工作。先调用 `workflow_guide` 取样例，再使用真实证据和产物替换样例值。

报告子任务可在分诊阶段用 [`evidence_collect`](analysis.md) 批量登记报告和日志，在测试侧豁免阶段用 `waiver_prepare` 准备材料。手动登记时可调用 `evidence_register` 登记当前阶段的日志。此处假设返回证据 ID 9 和任务版本 3。

```json
{"run_id":2,"revision":2,"kind":"log","location":"run-01/log/hilog.log","level":"confirmed","case_ids_json":"[1,2]","first_line":12,"last_line":20,"snapshot":true}
```

随后调用 `workflow_advance`。如果只掌握推断，可先用 `workflow_note` 记录下一步需要补充的依据。

```json
{"run_id":2,"revision":3,"stage":"triage","source":"manual","payload_json":"{\"classification\":\"framework\",\"conclusion\":\"日志显示初始化调用返回错误\",\"evidence_ids\":[9]}"}
```

- 产品或框架路径为 `triage → fix → smoke → mr → ci → ota → regression → done`。每一步都需完成当前阶段的校验。记录修复时列出相对工作区的文件，Git 根目录还会校验 HEAD。跨工作区或外部仓库的提交需要调用者核对。
- 测试侧路径为 `triage → waiver → done`。完成表示资料齐备，不代表平台批准。根因未明时选 unresolved，停留在分诊。
- 冒烟跳过需登记无可用设备的依据、原因、产品及源码版本。回归和豁免的 case_ids 需完整覆盖本组基线，独立调查使用空数组。只有冒烟通过且明确说明限制时才可用 `result=limited`、`smoke_only=true` 和 reason 收口。补跑时回退到 regression。
- 源文件变化、Git HEAD 变化或已登记证据失效会阻断推进，父任务重新计算覆盖。按 blockers 指示回退到失效阶段，重新登记证据。失败的冒烟或回归自动回到 fix。
- 文件须位于授权的数据目录。服务保存 SHA-256、大小与定位信息。快照在私有状态目录的 `runs/<ID>/evidence/` 下，默认上限为 10 MiB。原件失效时可使用摘要匹配的快照。HTTP(S) 链接只作索引，不发起请求，不能单独满足阶段要求。

服务检查数据结构、同一任务和阶段、证据完整性及版本关联。使用者负责复核文件内容能否支持结论。请先脱敏，禁止登记原始提示、完整会话、私钥和凭据。原文件内容变化后需重新核实，避免使用无关日志替代真实验证。

## 本轮授权

客户端依据用户明确指令登记授权。服务信任客户端转述，客户端名称仅用于审计。以下示例仅表示用户已授权两个同报告子任务对同一源码分支进行本地提交。

```json
{"revisions_json":"{\"2\":4,\"3\":7}","scope_json":"{\"workspace\":\"/work/src\",\"branch\":\"fix/display\",\"actions\":[\"git_commit\"]}"}
```

`authorization_check` 传 run_id 与仅包含一个动作的 scope_json，其余目标字段应与授权完全相同。版本不一致时整个批次回滚。新增子任务不继承已有授权。任务完成、取消、回退、重新分组或已登记目标发生冲突时，相应授权失效。

| 动作 | 额外目标字段 |
|---|---|
| git_commit、git_push | branch |
| mr_create、mr_update、evidence_publish | branch、target_branch |
| device_write、ota_upgrade、regression_run | serial、product |

检查结果只适用于当前阶段和当前目标。记录外部已完成的工作不授予执行权限。本服务不代替 GitLab 或设备端的权限控制，也不执行这些写操作。

## 扩展

通过 Python entry point 组 `debugloop.workflows` 注册 `Workflow` 实例。工作流名默认与 platform 一致，创建任务时也可单独指定。定义阶段模型、样例、转移函数、回退集合及动作。首次独立调查从 report 开始，报告子任务从 triage 开始。参见 [OpenHarmony 工作流](../providers/openharmony/src/debugloop_openharmony/workflow.py) 和 [独立工作流测试](../tests/test_engine.py)。
