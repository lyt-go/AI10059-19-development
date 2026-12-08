<script setup lang="ts">
/**
 * 批注复核工作台：
 * - 客服原文永远按纯文本（white-space: pre-wrap）呈现，不进入任何标记转换
 * - 批注只接受产品声明的段落/强调/列表，经 AST 白名单渲染
 * - 保存节点(origin=saved) 与预览节点(origin=preview) 分栏标注，中断恢复可辨
 * - 复核清单可撤回单份批注；普通坐席只看到仍批准的文字
 */
import { computed, onMounted, ref, shallowRef } from 'vue'
import MarkupView from './MarkupView'
import { parseMarkup, renderPlainText, type AstNode, type RuleVersion } from './markup'
import {
  annotationApi,
  type AnnotationDetail,
  type ChecklistRow,
  type Role,
} from './api'

const role = ref<Role>('reviewer')
const checklist = ref<ChecklistRow[]>([])
const selectedId = ref<number | null>(null)
const detail = shallowRef<AnnotationDetail | null>(null)
const message = ref('')
const busy = ref(false)

// 新建表单
const newTitle = ref('')
const newSource = ref('')

// 编辑器
const draft = ref('')
const previewRule = ref<RuleVersion>('v2')
const previewKey = ref('')
const localPreview = shallowRef<ReturnType<typeof parseMarkup> | null>(null)

// 门店交付表单
const deliverStore = ref('store-a')
const deliverMarkup = ref('')
const deliverRule = ref<RuleVersion>('v1')
const deliverEvidence = ref(false)

// 重演表单
const replayMarkup = ref('')
const replayRule = ref<RuleVersion>('v1')
const replayResult = shallowRef<{ ok: boolean; errors: string[]; ast: AstNode[]; text: string } | null>(null)

const annotation = computed(() => detail.value?.annotation ?? null)
const savedVersions = computed(() => detail.value?.versions.filter((v) => v.origin === 'saved') ?? [])
const previewVersions = computed(() => detail.value?.versions.filter((v) => v.origin === 'preview') ?? [])
const publicableVersions = computed(() => savedVersions.value.filter((v) => v.status !== 'withdrawn'))
// 合成原文 = 最近一次保存的批注源文，原样作为文本，不做任何标记解释。
const composedText = computed(() => savedVersions.value.at(-1)?.source_markup ?? '')

async function loadChecklist() {
  const data = await annotationApi.checklist(role.value)
  checklist.value = data.items
}

async function openDetail(id: number) {
  selectedId.value = id
  detail.value = await annotationApi.detail(id, role.value)
  draft.value = detail.value.versions.filter((v) => v.origin === 'saved').at(-1)?.source_markup ?? ''
  localPreview.value = null
  replayResult.value = null
}

async function createAnnotation() {
  if (!newTitle.value.trim() || !newSource.value.trim()) {
    message.value = '标题与客服原文均不能为空'
    return
  }
  const created = await annotationApi.create(newTitle.value, newSource.value)
  newTitle.value = ''
  newSource.value = ''
  await loadChecklist()
  await openDetail(created.id)
}

async function withBusy(fn: () => Promise<void>) {
  busy.value = true
  message.value = ''
  try {
    await fn()
  } catch (e) {
    message.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = false
  }
}

function makePreviewKey() {
  return `pv-${Date.now()}`
}

function doLocalPreview() {
  localPreview.value = parseMarkup(draft.value, previewRule.value)
}

async function saveDraft() {
  if (!detail.value) return
  await withBusy(async () => {
    const rev = annotation.value!.current_revision
    const res = await annotationApi.save(detail.value!.annotation.id, draft.value, rev)
    message.value = `已保存为版本 v${res.version_no}（origin=saved，新规则 ${res.parse.rule}）`
    await openDetail(detail.value!.annotation.id)
  })
}

async function savePreview() {
  if (!detail.value) return
  const id = detail.value.annotation.id
  await withBusy(async () => {
    const key = previewKey.value || makePreviewKey()
    previewKey.value = key
    const res = await annotationApi.preview(id, draft.value, previewRule.value, key)
    message.value = `预览节点 v${res.version_no} 已持久化（origin=preview, key=${key}）`
    await openDetail(id)
  })
}

async function publish(versionNo: number) {
  if (!detail.value) return
  await withBusy(async () => {
    await annotationApi.publish(detail.value!.annotation.id, versionNo,
      annotation.value!.current_revision)
    message.value = `版本 v${versionNo} 已签发，同一时刻只有一份有效签发`
    await openDetail(detail.value!.annotation.id)
    await loadChecklist()
  })
}

async function withdraw(versionNo: number) {
  if (!detail.value) return
  const version = detail.value.versions.find((v) => v.version_no === versionNo)
  if (!version) return
  const paragraphs = collectParagraphs(version.ast)
  const chosen = window.prompt(
    '撤回：粘贴要撤回的段落原文（留空取消）。可撤回段落：\n' + paragraphs.join('\n---\n'))
  if (!chosen) return
  await withBusy(async () => {
    const res = await annotationApi.withdraw(detail.value!.annotation.id, versionNo,
      [chosen], annotation.value!.current_revision) as { flagged_offline_uses: number }
    message.value = `段落已撤回，标记离线办结咨询 ${res.flagged_offline_uses} 笔待回查`
    await openDetail(detail.value!.annotation.id)
    await loadChecklist()
  })
}

async function deliver() {
  if (!detail.value) return
  const id = detail.value.annotation.id
  const publishedVersion = detail.value.annotation.published_version ?? 1
  await withBusy(async () => {
    const res = await annotationApi.deliver(id, {
      version_no: publishedVersion,
      store_id: deliverStore.value,
      markup: deliverMarkup.value,
      rule: deliverRule.value,
      evidence: deliverEvidence.value,
    }) as { delivery_id: number; parse: { errors: string[] } }
    message.value = `门店交付已登记 #${res.delivery_id}（规则 ${deliverRule.value}）`
      + (res.parse.errors.length ? `；规则提示：${res.parse.errors.join('；')}` : '')
    await openDetail(id)
    await loadChecklist()
  })
}

async function markEvidence(deliveryId: number) {
  if (!detail.value) return
  await withBusy(async () => {
    await annotationApi.evidence(detail.value!.annotation.id, deliveryId)
    message.value = `交付 #${deliveryId} 凭据已登记`
    await openDetail(detail.value!.annotation.id)
    await loadChecklist()
  })
}

async function runReplay() {
  if (!detail.value) return
  await withBusy(async () => {
    const res = await annotationApi.replay(detail.value!.annotation.id,
      replayMarkup.value, replayRule.value)
    replayResult.value = {
      ok: res.parse.ok, errors: res.parse.errors,
      ast: res.parse.ast as AstNode[], text: res.parse.text,
    }
    message.value = res.persisted_as_annotation === false
      ? `重演完成（${replayRule.value}）：仅解析留痕，未生成批注节点、未改训练原文`
      : '重演异常'
  })
}

async function choosePublic(versionNo: number) {
  if (!detail.value) return
  const id = detail.value.annotation.id
  await withBusy(async () => {
    await annotationApi.reconnect(id, {
      public_version: versionNo, expected_revision: annotation.value!.current_revision,
    })
    message.value = `v${versionNo} 被指定为复联后的公开稿`
    await openDetail(id)
    await loadChecklist()
  })
}

async function returnFragment() {
  if (!detail.value) return
  const id = detail.value.annotation.id
  const fragment = window.prompt('退回核查的冲突片段：')
  if (!fragment) return
  await withBusy(async () => {
    await annotationApi.reconnect(id, {
      return_fragments: [fragment], expected_revision: annotation.value!.current_revision,
    })
    message.value = '冲突片段已退回核查，批注进入 conflict 状态'
    await openDetail(id)
    await loadChecklist()
  })
}

const reconnectReport = ref<Awaited<ReturnType<typeof annotationApi.reconnectReport>> | null>(null)
async function loadReport() {
  if (!detail.value) return
  const id = detail.value.annotation.id
  reconnectReport.value = await annotationApi.reconnectReport(id)
}

async function copyText(text: string) {
  await navigator.clipboard.writeText(text)
  message.value = '已复制到剪贴板'
}

function collectParagraphs(ast: AstNode[]): string[] {
  const out: string[] = []
  const walk = (nodes: AstNode[]) => {
    for (const n of nodes) {
      if (n.type === 'paragraph') out.push(renderPlainText([n]))
      if (n.children) walk(n.children)
    }
  }
  walk(ast)
  return out
}

function isWithdrawn(versionNo: number, text: string) {
  return detail.value?.withdrawn_segments.some(
    (w) => w.version_no === versionNo && w.segment_text === text) ?? false
}

function switchRole() {
  role.value = role.value === 'reviewer' ? 'agent' : 'reviewer'
  selectedId.value = null
  detail.value = null
  reconnectReport.value = null
  loadChecklist()
}

onMounted(loadChecklist)
</script>

<template>
  <section class="ann-page">
    <div class="page-head">
      <div>
        <h2>批注复核（有限排版 · 可撤回）</h2>
        <p class="page-desc">
          原文按纯文本保留；批注仅支持段落、*强调* 与无序列表，渲染走节点白名单与 textContent，无任何可执行内容。
        </p>
      </div>
      <button class="btn" data-testid="role-switch" @click="switchRole">
        当前角色：{{ role === 'reviewer' ? '受权审核人' : '普通坐席' }}（点击切换）
      </button>
    </div>

    <p v-if="message" class="error-text" data-testid="global-message">{{ message }}</p>

    <!-- 复核清单 -->
    <h3>复核清单（结果回写）</h3>
    <table class="data-table" data-testid="checklist">
      <thead>
        <tr><th>ID</th><th>标题</th><th>状态</th><th>修订</th><th>版本数</th><th>撤回段</th><th>交付/待补凭据</th><th></th></tr>
      </thead>
      <tbody>
        <tr v-for="row in checklist" :key="row.id">
          <td>{{ row.id }}</td>
          <td>{{ row.title }}</td>
          <td>{{ row.status }}</td>
          <td>{{ row.revision }}</td>
          <td>{{ row.version_count }}</td>
          <td>{{ row.withdrawn }}</td>
          <td>{{ row.deliveries }} 份；待补：{{ row.pending_evidence_stores.join('、') || '无' }}</td>
          <td><button class="link" @click="openDetail(row.id)">详情/查验</button></td>
        </tr>
        <tr v-if="!checklist.length"><td colspan="8" class="empty-state">暂无批注复核单</td></tr>
      </tbody>
    </table>

    <!-- 新建复核单（仅审核人） -->
    <div v-if="role === 'reviewer'" class="panel">
      <h3>新建批注复核单（录入客服原文）</h3>
      <label class="create-field"><span>标题</span>
        <input v-model="newTitle" data-testid="new-title" placeholder="例如：退费口径批注" />
      </label>
      <label class="create-field"><span>客服原文（纯文本，换行/尖括号/实体字样原样保留）</span>
        <textarea v-model="newSource" data-testid="new-source" rows="5" class="code-area"></textarea>
      </label>
      <button class="btn primary" data-testid="create-btn" @click="withBusy(createAnnotation)">建立复核单</button>
    </div>

    <!-- 详情 -->
    <div v-if="detail && annotation" class="detail-grid">
      <div class="panel">
        <h3>#{{ annotation.id }} {{ annotation.title }}
          <span class="tag" :data-status="annotation.status">{{ annotation.status }}</span>
        </h3>

        <!-- 原文区：永远纯文本 -->
        <h4>客服原文（纯文本，不参与标记转换）</h4>
        <pre class="source-text" data-testid="source-text">{{ annotation.source_text }}</pre>
        <button class="btn small" data-testid="copy-source"
          @click="copyText(annotation.source_text)">复制原文</button>

        <!-- 合成原文：把批注源文按普通流文本呈现，* 与尖括号都是普通字符 -->
        <h4>合成原文（按文本显示；流内空白会被浏览器折叠，复制时换行呈空格）</h4>
        <div class="composed-text" data-testid="composed-text">{{ composedText }}</div>
        <button class="btn small" data-testid="copy-composed"
          @click="copyText(composedText)">复制合成原文（程序写入剪贴板，保留换行）</button>

        <!-- 编辑器（仅审核人） -->
        <template v-if="role === 'reviewer'">
          <h4>批注编辑器（有限排版）</h4>
          <textarea v-model="draft" data-testid="markup-input" rows="7" class="code-area"></textarea>
          <div class="row-actions wrap">
            <label>预览规则
              <select v-model="previewRule" data-testid="preview-rule">
                <option value="v2">v2 新预览规则（收紧）</option>
                <option value="v1">v1 交付旧规则</option>
              </select>
            </label>
            <button class="btn" data-testid="local-preview" @click="doLocalPreview">本地预览</button>
            <button class="btn" data-testid="save-preview" :disabled="busy" @click="savePreview">持久化预览节点</button>
            <button class="btn primary" data-testid="save-btn" :disabled="busy" @click="saveDraft">保存批注（v2 校验）</button>
          </div>
          <div v-if="localPreview" class="panel inner" data-testid="local-preview-box">
            <p :class="localPreview.ok ? 'ok-text' : 'error-text'">
              {{ localPreview.rule }} 解析{{ localPreview.ok ? '通过' : '未通过' }}：
              {{ localPreview.errors.join('；') || '无错误' }}
            </p>
            <MarkupView :ast="localPreview.ast" />
          </div>
        </template>
      </div>

      <div class="panel">
        <h4>保存的批注版本（origin=saved）—— 可撤回单份批注</h4>
        <div v-for="v in savedVersions" :key="v.version_no" class="version-card" data-testid="saved-version">
          <div class="version-head">
            <strong>v{{ v.version_no }}</strong>
            <span class="tag">{{ v.status }}</span>
            <span class="muted">规则 {{ v.rule }} · {{ v.created_at }}</span>
          </div>
          <pre class="source-text small" data-testid="version-source">{{ v.source_markup }}</pre>
          <MarkupView :ast="v.ast" />
          <button class="btn small" :data-testid="'copy-v' + v.version_no"
            @click="copyText(v.plain_text)">复制批注纯文本</button>
          <template v-if="role === 'reviewer'">
            <button class="btn small" data-testid="publish-btn" :disabled="v.status === 'withdrawn'"
              @click="publish(v.version_no)">签发此版本</button>
            <button class="btn small danger" data-testid="withdraw-btn"
              :disabled="v.status === 'withdrawn'" @click="withdraw(v.version_no)">撤回段落</button>
          </template>
        </div>

        <h4>预览生成的节点（origin=preview，与保存节点分离）</h4>
        <div v-for="v in previewVersions" :key="v.version_no" class="version-card preview"
             data-testid="preview-version">
          <div class="version-head">
            <strong>预览 v{{ v.version_no }}</strong>
            <span class="muted">key={{ v.preview_key }} · 规则 {{ v.rule }}</span>
          </div>
          <p v-if="v.ast.length" class="muted">预览节点不进入保存版本，仅用于中断恢复时辨认来源。</p>
          <MarkupView :ast="v.ast" />
        </div>
        <p v-if="!previewVersions.length" class="muted">尚无预览节点，中断恢复后这里仍与保存版本明确区分。</p>
      </div>

      <!-- 门店离线交付 -->
      <div v-if="role === 'reviewer'" class="panel">
        <h4>两家独立获准门店的离线交付（同一批准批注的不同有限排版）</h4>
        <div class="row-actions wrap">
          <label>门店
            <select v-model="deliverStore" data-testid="deliver-store">
              <option v-for="s in detail.stores" :key="s.store_id" :value="s.store_id">{{ s.name }}</option>
            </select>
          </label>
          <label>规则
            <select v-model="deliverRule" data-testid="deliver-rule">
              <option value="v1">v1 交付时旧规则</option>
              <option value="v2">v2 收紧后规则</option>
            </select>
          </label>
          <label><input type="checkbox" v-model="deliverEvidence" data-testid="deliver-evidence" /> 已收到中心交付凭据</label>
        </div>
        <textarea v-model="deliverMarkup" data-testid="deliver-markup" rows="4" class="code-area"></textarea>
        <button class="btn primary" data-testid="deliver-btn" @click="deliver">登记离线展示/交付</button>

        <table class="data-table inner-table" data-testid="delivery-table">
          <thead><tr><th>#</th><th>门店</th><th>规则</th><th>凭据状态</th><th>交付排版（AST 渲染）</th><th></th></tr></thead>
          <tbody>
            <tr v-for="d in detail.deliveries" :key="d.id">
              <td>{{ d.id }}</td><td>{{ d.store_id }}</td><td>{{ d.rule }}</td>
              <td :data-testid="'evidence-' + d.id">{{ d.evidence_status === 'evidence_received' ? '凭据已收' : '仅展示，待补凭据' }}</td>
              <td><MarkupView :ast="d.ast" /></td>
              <td>
                <button v-if="d.evidence_status !== 'evidence_received'" class="btn small"
                  data-testid="mark-evidence" @click="markEvidence(d.id)">登记凭据</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 历史规则重演 -->
      <div v-if="role === 'reviewer'" class="panel">
        <h4>历史规则重演（未预览样例；只解析留痕，不生成批注节点）</h4>
        <textarea v-model="replayMarkup" data-testid="replay-input" rows="4" class="code-area"></textarea>
        <div class="row-actions">
          <select v-model="replayRule" data-testid="replay-rule">
            <option value="v1">v1 旧规则（允许嵌套）</option>
            <option value="v2">v2 新规则（禁止嵌套）</option>
          </select>
          <button class="btn" data-testid="replay-btn" @click="runReplay">重演</button>
        </div>
        <div v-if="replayResult" data-testid="replay-result">
          <p :class="replayResult.ok ? 'ok-text' : 'error-text'">
            {{ replayResult.ok ? '通过' : '被收紧拒绝' }}：{{ replayResult.errors.join('；') || '无错误' }}
          </p>
          <MarkupView :ast="replayResult.ast" />
        </div>
      </div>

      <!-- 复联处置与回查 -->
      <div v-if="role === 'reviewer'" class="panel">
        <h4>复联处置与回查</h4>
        <div class="row-actions wrap">
          <button class="btn" data-testid="load-report" @click="loadReport">生成回查报告</button>
          <button class="btn" data-testid="return-fragment" @click="returnFragment">冲突片段退回核查</button>
          <button v-for="v in publicableVersions" :key="v.version_no"
                  class="btn" :data-testid="'public-' + v.version_no" @click="choosePublic(v.version_no)">
            指定 v{{ v.version_no }} 为公开稿
          </button>
        </div>
        <table v-if="reconnectReport" class="data-table inner-table" data-testid="reconnect-report">
          <thead><tr><th>办结咨询</th><th>坐席/门店</th><th>被撤片段</th><th>责任人与动作</th></tr></thead>
          <tbody>
            <tr v-for="c in reconnectReport.consultations_to_review" :key="c.consultation_id">
              <td>{{ c.consultation_id }}</td>
              <td>{{ c.seat_id }} / {{ c.store_id ?? '中心' }}</td>
              <td>{{ c.segment_text }}</td>
              <td>{{ c.owner }}：{{ c.action }}</td>
            </tr>
            <tr v-if="!reconnectReport.consultations_to_review.length">
              <td colspan="4" class="empty-state">没有展示过被撤部分的办结咨询</td>
            </tr>
          </tbody>
        </table>
        <p v-if="reconnectReport" class="muted" data-testid="evidence-summary">
          缺凭据门店：{{ reconnectReport.stores_without_evidence.join('、') || '无' }}；
          公开稿版本：{{ reconnectReport.public_version ? 'v' + reconnectReport.public_version : '未指定' }}
        </p>
      </div>

      <!-- 审计事件 -->
      <div class="panel">
        <h4>复核记录（审计事件，含曾经签发的排版）</h4>
        <ul class="event-list" data-testid="event-list">
          <li v-for="e in detail.events" :key="e.id">
            <code>{{ e.created_at }}</code> {{ e.actor }}（{{ e.role }}）<strong>{{ e.action }}</strong>
            <span class="muted">{{ e.detail }}</span>
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<style scoped>
.ann-page { display: flex; flex-direction: column; gap: 12px; }
.panel { background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; }
.panel.inner { background: #f8fafc; margin-top: 8px; }
.detail-grid { display: grid; grid-template-columns: 1fr; gap: 12px; }
.code-area { width: 100%; font-family: ui-monospace, Menlo, monospace; border: 1px solid var(--border);
  border-radius: 6px; padding: 8px; white-space: pre-wrap; }
.source-text { white-space: pre-wrap; background: #f1f5f9; border: 1px solid var(--border);
  border-radius: 6px; padding: 8px; margin: 6px 0; font-family: ui-monospace, Menlo, monospace; }
.source-text.small { font-size: 12px; }
.composed-text { white-space: normal; background: #fffbeb; border: 1px solid var(--border);
  border-radius: 6px; padding: 8px; margin: 6px 0; font-family: ui-monospace, Menlo, monospace; }
.version-card { border: 1px solid var(--border); border-radius: 8px; padding: 10px; margin-bottom: 10px; }
.version-card.preview { border-style: dashed; background: #f8fafc; }
.version-head { display: flex; gap: 8px; align-items: center; }
.tag { font-size: 12px; background: #e2e8f0; border-radius: 10px; padding: 1px 8px; }
.muted { color: var(--muted); font-size: 12px; }
.ok-text { color: #047857; }
.danger { color: #b42318; border-color: #fecaca; }
.btn.small { padding: 3px 8px; font-size: 12px; margin: 4px 4px 0 0; }
.wrap { flex-wrap: wrap; margin: 6px 0; }
.inner-table { margin-top: 8px; }
.event-list { list-style: none; padding: 0; margin: 0; font-size: 12px; }
.event-list li { padding: 4px 0; border-bottom: 1px dashed var(--border); }
.markup-view :deep(p) { margin: 6px 0; white-space: pre-wrap; }
.markup-view :deep(ul) { margin: 4px 0; padding-left: 20px; }
.markup-view :deep(em) { background: #fef3c7; padding: 0 2px; }
</style>
