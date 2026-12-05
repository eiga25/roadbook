# 字段速查

什么时候读：第一次写某一类内容之前（必填缺了脚本也会报，但先看一眼省一次往返）。

## 字段速查（`*` = 必填；编号由你按集合往下排）

| 集合（编号） | 字段 |
|---|---|
| `meta` | `name`* · `lang`（`zh` 缺省 / `en`：页面与脚本输出的语言，建文件时 `--lang` 定）· `kind`（见 `kinds.md`）· `labels`（可选：这个项目自己的叫法，`{"personas": "同行的人"}`）· `oneLiner` · `impactFrom`（`{"story":0,"issue":0}`，init 已写好）· `rev` / `updated`（脚本维护，别手改） |
| `why` | `background` · `goals` · `nonGoals`（都是段落数组） |
| `personas`（P1） | `name`* · `who`* · `frequency` · `skill` · `motivation` · `pains`（字符串数组） |
| `journeys`（J1） | `persona`*（P 编号）· `title`* · `steps`：每步 `stage`* · `doing`* · `pain`（没有卡点就省掉或写空串） |
| `scenarios`（S1） | `persona`* · `title`* · `when`* · `want`* · `so` |
| `capabilities`（C1，页面上叫「需求项」） | `title`* · `desc` · `scenarios`（S 编号数组）· `priority`（`must` / `should` / `could`，缺省 should） |
| `requirements`（R1，页面上叫「约束」） | `group`*（边界与非目标 / 非功能需求 / 假设与开放问题）· `title`* · `body`（段落数组） |
| `design`（D1） | `group`*（概述 / 产品设计 / 技术设计）· `title`* · `summary`（技术设计必填，白话一句）· `body`（段落数组） |
| `plan` 阶段（ph1）→ `sprints` 迭代（sp1） | 阶段：`title`* · `goal` · `accept` · `note` · `review` · `sprints`；迭代：`title`* · `goal` · `accept` · `note` · `review` · `items`（`goal` = 这一轮想做成什么；`accept` = 怎么算做完，文字数组；`note` = 备注；`review` = 收口回顾，做完后写两三句；文字各 ≤500 字——页面上点「细节」能看到）|
| 条目（st1 / is1，在迭代的 `items` 或顶层 `backlog`） | `title`* · `status`*（五态）· `from`（C / R 编号）· `design`（D 编号）· `impact`（任意编号，或 `["无"]`）· `what` · `accept`（字符串数组）· `result` · `note` · `startedAt` / `closedAt`（状态变成进行中 / 完成时 **`rb.py` 自动记**，UTC 带 Z，别手写）· `type`（st：`biz` 功能〔缺省〕/ `tech` 技术 / `pm` 梳理；is：`bug` 缺陷〔缺省〕/ `enhancement` 改进 / `process` 流程 / `design` 设计 / `config` 配置） · `due`（期限，`"2026-12-20"`）· `owner`（谁来办）· `waiting`（`{"for": "在等什么", "until": "到哪天"}`，只和 `blocked` 一起用）——三样都可选，见 `items.md`|
| `works`（W1，页面上叫「作品」） | `title`* · `entry`（必填：`{"kind": "file" / "folder" / "url" / "text", "value": 路径（相对于手册所在文件夹）/ 网址 / 那段文字（≤2000 字）}`）· `how`（怎么试，一句白话）· `state`（`draft` 草稿 / `usable` 能用 / `released` 已发布，缺省 draft）· `role`（`final` 成品 / `preview` 阶段版本 / `part` 组成部分，缺省 final）· `from`（兑现哪些需求项，C 编号）· `design`（D 编号）· `summary`（组成概况，**`rb.py` 每次写入自动算，别手写**）· `versions`（历史版本，**只经 `rb.py snapshot` 写**：`label` · `at` · `text` / `path` / `ref` 三选一 · `note`）|
| 任何元素（P / J / S / C / R / D / W 与计划条目）都可有 | `attachments`：`[{"file": "D2/1.首页草图.png", "label": "首页草图"}]`——**只经 `rb.py attach` 写，别手填**（见 `works.md`） |
| `prefs`（协作偏好，一块，不是列表；老文件没有也行） | `level`（`novice` 刚接触 / `skilled` 熟手 / 空）· `write`（`draft` 先看草稿再写 / `direct` 直接写 / 空）· `advice`（`recommend` 要推荐 / `options` 要选项 / 空）· `open`（`auto` 需要时帮我打开页面 / `never` 别帮我打开 / 空 = 照默认）· `focus`（他最在意的，文字数组）· `notes`（别的习惯，文字数组）· `declined`（不要再提的建议：`[{"text": "…", "date": "2026-11-27"}]`，text 必填；是节奏信号就加 `"code"`）。只记他**说过**的，别从一两句话里猜 · `depth`（详略：`lean` 精简 / `standard` 标准〔缺省〕/ `full` 完整）· `weight`（单独调某一块：`{"journeys": "skip"}`，值 `must` 认真做 / `light` 从简 / `skip` 不填；`why` 不能调）· `digest`（会话摘要记多细：空 / `on` 标准〔默认就记〕· `brief` 简要 · `detailed` 详细 · `off` 不记）——见 `kinds.md`与章程第 11 条 |
| `log`（修改记录，由 `rb.py` 追加，**不用 `set` 写**） | `[{"rev": 12, "date": "2026-11-27", "at": "2026-11-27T16:12:00Z", "text": "新增画像：我妈"}]`（`at` 是 UTC 时刻，页面按用户时区显示）——`text` 来自 `set --msg` 或自动生成 |
| `sessions`（会话摘要，T1…，**只用 `rb.py note` 记，不用 `set` 写**） | `title` · `summary`（一句话概括）· `startedAt` / `updatedAt` / `revFrom` / `revTo`（脚本维护）· `points`：`[{"n": 1, "kind": "decision" 决定 / "done" 做了 / "open" 还没定, "text": "…", "refs": ["C1"], "details": ["…"], "resolvedIn": "T3"}]` |
| 需求项 / 设计 / 作品都可有 | `parent`（上级，同一类的编号；最多三层、不成环；设计须同一组）|
| 画像 / 旅程 / 场景 / 需求项 / 约束 / 设计都可有 | `certainty`（`pending` 待定 / `settled` 确定〔缺省，不用写〕/ `questioned` 存疑 / `retired` 已废弃）· `certaintyNote`（已废弃必填：为什么不要了）|
| `feedback`（F1） | `text`* · `target`（编号；`why.background` / `why.goals` / `why.nonGoals`；空 = 整个项目）· `date` · `status`（`open` / `done`）· `reply` |

段落数组：每项一段，支持 `**加粗**`、`` `代码` ``、`[链接](https://…)`，以「- 」开头的段落画成列表。
