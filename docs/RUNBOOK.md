# PROOF REGISTER运行手册

更换班次或复算派单时使用。先确认 `/health` 返回 `ok`，再检查以下入口和凭证中的 `run_id`。

| 文档或路由 | 用途 |
|---|---|
| `sample_data/print_tickets_sample.json` | 同时提供拟合、校准、回放和当班的样例 |
| `GET /api/proofswatch/overview` | 默认额度和样例处置 |
| `POST /api/proofswatch/run` | 用 `capacity` 和 `strategy` 调整派单，也可同时提供 `records` 与 `as_of` |
| `GET /api/proofswatch/stages/<环节>` | 样例的分环节核对，可传相同额度、策略；条件证据环节 slug 为 `condition_evidence` |

导入 JSON 对象时 `records` 为 1–2500 条单据，`as_of` 为整数工日；默认第 96 日。额度接受 1–60，策略接受 `balanced` 或 `focus`。入站异常保留于第一环节。整批缺少成熟窗口时响应 422 并给出原因。

响应中的 `evidence_ledger` 给出本班证据裁决：`bands` 为封窗冻结的纸况/墨路分位切点，`cells` 为每个作业区各条件格采用的阳性、阴性证据单号与当班命中单数，`omitted` 为未确认或条件缺测的剔除清单，`gates` 为逐张当班票的支撑裁决（`EXACT_CONDITION` / `NEAR_CONDITION` / `SINGLE_CLASS_CELL` / `NO_COHORT_HISTORY` / `CONDITION_NOT_MEASURED`）。失去双类支撑的票在派单环节以 `EVIDENCE_SUPPORT_GAP` 转人工，不占用工位；`evidence_stamp` 是台账内容指纹，`metrics` 末项为剩余工位。每张票的 `条件证据` 字段回链其采用的历史证据单号。

```sh
docker compose exec -T app python -m proofswatch.entry evaluate --input sample_data/print_tickets_sample.json --capacity 9
```

在网页筛选单号、作业区或原因，点击结果中的单号查看完整字段与处置证据。下载 JSON 可检视结果、对照原始资料摘要和模型特征版本。
