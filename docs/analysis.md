# 从 XTS 报告到本地豁免草稿

统一入口 `debugloop-mcp` 和独立服务 `debugloop-analysis` 都提供以下 9 个工具。工作流操作需要统一入口或同时安装 `debugloop-workflow`。两个客户端应共享数据目录和状态目录。

| 工具 | 用途 |
|---|---|
| `analysis_capabilities` | 查询已安装分析器和支持的格式 |
| `issue_analyze` | 整理现象、预期、实际和复现步骤，列出缺项 |
| `report_analyze` | 比较可枚举明细 `counts`、模块统计和汇总表头 `report_header` |
| `report_failed_cases` | 分页读取失败、阻塞、未知条目与报告摘录 |
| `report_triage` | 关联模块日志，返回用例 ID、行号、排查线索和建议检查项 |
| `log_extract` | 在指定日志内按字面值和可选时间范围定位上下文 |
| `evidence_collect` | 向分诊子任务写入报告和日志证据索引，可选快照 |
| `waiver_prepare` | 在本地生成测试侧豁免材料，工作流模式下可登记完整草稿 |
| `waiver_validate` | 只读校验草稿文件、申请记录和 ZIP 内容 |

## 先只读分诊

假设 `DEBUGLOOP_DATA_ROOT` 下有 `run-01/result/Example.xml`、`run-01/log/Example/hilog.gz` 和已脱敏的源码片段 `src/Check.ets`。将下列 JSON 作为对应工具的参数。

1. 用 `report_analyze` 传入 `{"report_dir":"run-01"}`。xDevice 优先使用模块明细，缺少明细时回退到 `summary_report.xml`。汇总表头没有可读计数时返回空对象。表头的 `disabled` 可能包含没有落盘的用例，工具只导入实际可枚举的异常条目。
2. 用 `report_triage` 获取第一页。单页最多 50 条，传回 `next_offset` 继续查询。单独读报告时，ID 按当前报告中异常条目的顺序从 1 编号，报告变动后应重新查询。

```json
{"report_dir":"run-01","offset":0,"limit":10,"context":2}
```

`status="disable"` 且消息含 `mark blocked` 的条目计为阻塞。无阻塞或失败证据的禁用项计为跳过。空模块或不可用模块以未知条目保留，需核对执行记录。

服务在 `log/<模块>/` 内递归查找 hilog、module_run.log 等明文或 gzip 日志，每个用例最多返回三个文件的匹配窗口。优先展示含失败、超时或断言提示的命中行。模块内重名返回 `ambiguous`，缺少用例名返回 `no_case_name`，未找到返回 `not_found`。即使是 `name_match`，也要复核调用时间、断言与设备状态。工具保留 `root_cause=unresolved`。

用 `log_extract` 进一步核对时间。起止时间须成对提供，含端点，跨午夜时如下面所示。时间取每行第一个 HH:MM:SS，跨多天的同一时刻会同时命中。上下文可以延伸到窗口外。

```json
{"path":"run-01/log/Example/hilog.gz","keyword":"Rotate","start_time":"23:59:50","end_time":"00:00:10","context":3}
```

## 登记证据与交接

按[报告工作流示例](workflows.md#从混合报告开始)导入报告并分配用例。以下假设子任务为 2，版本为 2，分配到的用例 ID 为 17。

1. 用 `report_triage` 传入 `{"run_id":2}`。父任务可看全报告，子任务只看已分配条目。此模式使用数据库中的 ID，禁止同时传 `report_dir`。若异常条目的内容或顺序与导入基线不一致，需复核后新建报告任务。
2. 用 `evidence_collect` 传入 `{"run_id":2,"revision":2,"case_ids_json":"[17]","snapshot":false}`。省略用例列表时选取整组，每批最多 50 条。逐项登记 XML 和命中日志，未匹配的用例在 `unmatched` 中列出。证据级别描述文件来源，根因仍需人工判断。快照复制整份文件，gzip 文件还会检查解压后大小与常见凭据。
3. 另一客户端用 `workflow_resume` 读取最新版本和证据。确认测试侧原因后才调用 `workflow_advance`。下例假设返回的版本为 4、证据 ID 为 9 和 10。产品和框架问题走修复路径，未定位时保留分诊状态。

```json
{"run_id":2,"revision":4,"stage":"triage","payload_json":"{\"classification\":\"test\",\"conclusion\":\"已复核测试夹具的期望值与用例前置条件不一致\",\"evidence_ids\":[9,10]}"}
```

## 生成和复核材料

调用 `waiver_prepare` 时填写已经核实的原因和申请理由。工作流模式要求 OpenHarmony 测试侧子任务处于 `waiver` 阶段，证据有效，并完整覆盖本组 1–50 条用例。

```json
{
  "run_id": 2,
  "revision": 5,
  "cause": "测试夹具使用了与前置条件不一致的期望值。",
  "justification": "申请本轮豁免该用例，修正夹具后按相同前置条件复测。",
  "metadata_json": "{\"category\":\"ACTS\",\"device\":\"sample-board\",\"version\":\"6.1\",\"environment\":\"实验室，按用例前置条件单独复测\",\"report\":\"report-1\"}",
  "source_refs_json": "{\"17\":{\"path\":\"src/Check.ets\",\"line\":12}}"
}
```

独立生成时移除 `run_id` 和 `revision`，改传 `"report_dir":"run-01"` 和 `"case_ids_json":"[1]"`，同时将源码映射中的键改成独立分诊返回的 ID。源码相对于数据目录，行号从 1 开始。分类默认 ACTS，可选 HATS、DCTS。原因与理由由调用者提供，理由最多 5000 字。

每次生成都会在数据目录的 `debugloop-drafts/` 下新建独立目录。每个模块共享一份 DOCX，每个套件各有一份三节式 TXT、一个 ZIP 和一条申请记录。ZIP 包含模块说明、本套件 TXT、证据摘录和日志、源码定位图。中文截图建议安装 Noto Sans CJK 字体。

- 用 `waiver_validate` 传入返回的 `draft_dir`。检查 `valid` 及 `complete` 两项。结构有效但缺元数据、日志或源码时，按 `missing` 补充后重新生成。校验会比对本地清单、记录、TXT 和 ZIP，不能验证证据真伪或判断申请理由是否成立。
- 完整的工作流草稿会登记 ZIP 证据并返回新版本与 `waiver_payload`。人工检查后，调用 `workflow_advance`，传入最新版本、`stage="waiver"` 和序列化为 JSON 字符串的 `payload_json`。完成后结果为 `waiver_ready`。附件移走或内容改变会影响工作流证据复核。
- 草稿只落本地，工具不会向平台提交。报告与日志查询可返回原始片段。生成材料时会遮盖部分常见路径、URL、IP、令牌和序列号，仍须逐页核对文本、截图和模块共享内容。使用前先脱敏，不要将私有日志、草稿或凭据提交到代码仓库。
