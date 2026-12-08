# 批注复核子系统（有限排版 · 可撤回 · 离线交付 · 规则重演）

在既有「智能客服意图分类训练系统」上新增的独立子系统，与原 20 个 CRUD 模块互不影响
（独立路由前缀 `/api/annotation`、独立 SQLite `runtime/annotation.sqlite3`、独立前端路由
`/annotation-review`）。

## 目录

```text
backend/app/annotation/
  markup.py    有限排版解析器（Python）：段落 / *强调* / 无序列表（v1 允许嵌套，v2 禁止）
  storage.py   独立 SQLite：批注、版本、审计事件、门店/设备、交付凭据、离线使用、撤回片段、培训移交
  service.py   领域规则：保存/预览/签发/撤回/并发乐观锁/交付/重演/复联处置/角色过滤
  router.py    HTTP 路由（X-Role: reviewer / agent）
frontend/src/annotation/
  markup.ts            与 Python 同算法的 TypeScript 解析器
  MarkupView.ts        AST 白名单渲染（仅 p/ul/li/em + textContent，无 v-html、无可执行内容）
  AnnotationReview.vue 复核工作台
  api.ts               接口封装
scripts/
  api_scenario.py      端到端 API 场景（59 项断言）
  cross_lingual.py     Python/TS 解析器跨语言一致性 + 幂等 + 防提升
e2e/e2e.js             Playwright 真实浏览器验证（46 项断言）
```

## 需求 → 实现 → 验证对照

| 需求 | 实现 | 验证 |
| --- | --- | --- |
| 保留原文，建立可撤回批注与复核记录 | 原文存 `annotations.source_text` 纯文本；批注独立版本化；全部动作写 `audit_events` | API 场景 1/14、E2E 审计事件 |
| 详情里合成原文的强调标记显示为普通字符、复制换行变空格 | 「合成原文」面板按流文本（`white-space:normal`）原样显示 `*` 与尖括号；原生选择复制时换行被浏览器折叠为空格；程序复制（剪贴板 API）保留换行，两种来源均可解释 | E2E「合成原文」「原生选择复制」「程序复制」 |
| 原文区始终按文本显示 | `<pre class="source-text">` 纯文本，不进入任何标记转换 | E2E「原文区只有 pre 文本节点」 |
| 批注只允许段落/强调/列表 | 解析器节点白名单 + 渲染器元素白名单，文本走 textContent，`<script>`、`&lt;` 永远是字符 | E2E「尖括号脚本不产生 script 元素」 |
| 预测输入与训练样本只用真实输入 | `/api/annotation/real-input` 拒绝 `as_annotation`；既有 `/api/intent/predict` 仍只收原始 text | API 13、E2E「预测/训练只接受真实输入」 |
| 两家独立获准门店各自不同的有限排版 | `stores` 白名单 + `deliveries` 按门店留痕；非获准门店 403 | API 6、E2E「两份不同门店排版」 |
| 只收到一家凭据时规则已收紧，两家都保留补证权 | 交付凭据状态 `shown/evidence_received`，可随时补登记；保存接口固定 v2 | API 9、E2E「补证权保留」 |
| 离线培训席拿到已批准批注；撤回时可能已用于办结咨询；新预览同时收紧 | `training_handovers` + `offline_uses`；撤回标记关联咨询；保存/预览默认 v2 | API 7/8、E2E 撤回回查 |
| 两台设备不能在同一笔保存完成 | 写事务 `BEGIN IMMEDIATE` + 修订号乐观锁（`expected_revision`），后到者 409 | API 5/11b、E2E「并发保存/签发」 |
| 签发与撤回同时提交，只认一份有效签发 | 同一串行事务 + 修订号；先到者胜，输家刷新修订号可重做（撤回全胜后旧版不可再签发） | API 11b |
| 结果回写复核清单，详情可查验曾签发排版 | `/checklist` + 版本表与 publish 审计事件永久保留 | API 12b/14 |
| 中断恢复后分清保存原文与预览节点 | 版本带 `origin=saved|preview` 与 `preview_key`，前端分栏 | E2E「中断恢复后可区分」 |
| 不含可执行内容的标记样例，真实浏览器比对录入/保存/重开/再编辑的文本与元素树 | MarkupView 白名单渲染 + Playwright 比对 outerHTML/innerText | E2E 全流程 |
| 重复转换不提升格式、不丢中文/换行/实体 | canonical 幂等；纯文本再解析不产生 em/list；跨语言 4 字段一致 | cross_lingual.py |
| 重开后在批注与原文分别复制同段特殊文字，核对剪贴板与元素树、解释来源 | 批注复制来自 AST 摊平文本（无星号），原文复制来自纯文本字段（逐字保留）；元素树区分 pre 与 p/ul/li/em | E2E「两处来源」 |
| 审核页区分原文与批注、可撤回单份批注 | 独立面板 + 段落级撤回（支持部分撤回） | E2E 撤回单段 |
| 复联后指出哪些办结咨询展示过被撤部分并交人回查 | `/reconnect-report` 列出咨询、坐席/门店、责任人与联系客户动作 | API 9、E2E C-2002 |
| 普通坐席只看仍批准文字；审核人可对未预览无害样例重演旧规则；不能把训练原文改成批注节点 | 角色过滤（部分撤回剔除被撤段、保留其余）；`/replay` 只解析留痕不写版本表 | API 10/11、E2E 角色隔离与重演 |
| 复联后可指定公开稿或退回冲突片段，并解释交付呈现与联系人 | `/reconnect` 两种处置；报告分别解释凭据与责任人 | API 12、E2E 复联处置 |
| 用未预览无害嵌套样例重演两家门店当时规则，分别核对文字与元素 | 门店各交付一份 v1 嵌套样例，逐门店核对 innerText 与 outerHTML | E2E「store-a/store-b 嵌套核对」 |

## 有限排版语言

- 段落：空行分隔
- 强调：成对 `*...*` → `<em>`；未闭合/空标记在 v2 报错并按普通字符处理
- 列表：行首 `- `，每 2 空格缩进一级；v1 最多 3 级且允许嵌套，v2 仅 1 级
- 其余全部字符（含 `<`、`>`、`&`、`&lt;`、中文、换行）一律为文本，重复转换幂等

解析产出纯数据 AST，渲染端只按节点类型白名单创建元素、文本写入 textContent，
因此不存在 HTML 注入或可执行内容。

## 运行

```bash
# 后端
cd backend && ./run.sh
# 前端
cd frontend && npm run dev   # 打开 http://127.0.0.1:5173/annotation-review

# 验证
python3 scripts/api_scenario.py
python3 scripts/cross_lingual.py
cd e2e && node e2e.js        # 需 Playwright Chromium
```
