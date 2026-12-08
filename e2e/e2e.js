/**
 * 真实浏览器（Chromium）端到端验证：
 * 录入 → 保存 → 重新打开 → 再次编辑后的文本与元素树；
 * 剪贴板实际内容；并发保存/签发；双门店交付；撤回与复联回查；角色隔离；历史规则重演。
 */
const { chromium } = require('playwright')

const BASE = 'http://127.0.0.1:5173'
const API = 'http://127.0.0.1:8000/api/annotation'
const results = []
function check(name, cond, detail = '') {
  results.push({ name, ok: !!cond, detail: cond ? '' : String(detail) })
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${cond ? '' : '  -> ' + detail}`)
}

async function api(path, body, role = 'reviewer', method = 'POST') {
  const resp = await fetch(API + path, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-Role': role },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  let payload = null
  try { payload = await resp.json() } catch { /* noop */ }
  return { status: resp.status, payload }
}

const SPECIAL_SOURCE = '客服原文第一行\n第二行含 <b>加粗</b> 与 &lt;实体&gt; 和 &amp; 字样\n\n空行后的中文段落'
const MARKUP = [
  '我们承诺*两个工作日*内处理，尖括号 <script> 仅作字符。',
  '',
  '- 材料一：身份证',
  '- 材料二：*退费申请*',
  '',
  '实体字样 &lt;div&gt; 与中文均保留。',
].join('\n')

const NESTED_UNSEEN = '未曾预览的嵌套样例\n\n- 外层条目\n  - 内层 *重点*\n  - 同层第二条'

;(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox', '--disable-gpu'] })
  const context = await browser.newContext({ permissions: ['clipboard-read', 'clipboard-write'] })
  const page = await context.newPage()
  page.on('pageerror', (e) => check('页面无未捕获脚本错误', false, e.message))
  let dialogResponse = ''
  page.on('dialog', async (d) => { await d.accept(dialogResponse) })

  await page.goto(BASE + '/annotation-review')
  await page.waitForSelector('[data-testid="checklist"]')

  // 1. 录入含换行/尖括号/实体的客服原文并建立复核单
  await page.fill('[data-testid="new-title"]', '退费口径批注（浏览器验证）')
  await page.fill('[data-testid="new-source"]', SPECIAL_SOURCE)
  await page.click('[data-testid="create-btn"]')
  await page.waitForSelector('[data-testid="source-text"]')
  const sourceText = await page.locator('[data-testid="source-text"]').innerText()
  check('原文区按纯文本保留换行/尖括号/实体字样', sourceText === SPECIAL_SOURCE, sourceText)

  const sourceTree = await page.locator('[data-testid="source-text"]').evaluate((el) => el.outerHTML)
  check('原文区只有 pre 文本节点、无标记元素',
    sourceTree.includes('<pre') && !sourceTree.includes('<em>') && !sourceTree.includes('<b>'),
    sourceTree)

  // 2. 录入有限排版批注，本地预览（TS 解析器）后保存（Python 解析器）
  await page.fill('[data-testid="markup-input"]', MARKUP)
  await page.click('[data-testid="local-preview"]')
  await page.waitForSelector('[data-testid="local-preview-box"] .markup-view')
  const localView = page.locator('[data-testid="local-preview-box"] .markup-view').first()
  const localTree = await localView.evaluate((el) => el.outerHTML)
  const localInner = await localView.innerText()
  check('强调标记渲染为 em 元素而非显示星号', localTree.includes('<em') && !localInner.includes('*'))
  check('尖括号脚本不产生 script 元素、只作字符',
    (await page.locator('[data-testid="local-preview-box"] script').count()) === 0
      && localInner.includes('<script>'))
  check('列表渲染为 ul/li', localTree.includes('<ul') && localTree.includes('<li'))

  await page.click('[data-testid="save-btn"]')
  await page.waitForSelector('[data-testid="saved-version"]')
  const savedView = page.locator('[data-testid="saved-version"] .markup-view').first()
  const savedTree = await savedView.evaluate((el) => el.outerHTML)
  check('Python 与 TS 解析器渲染出的元素树一致', savedTree === localTree,
    `\nPY:${savedTree}\nTS:${localTree}`)
  const savedInner = await savedView.innerText()
  check('渲染文字保留中文与实体字样、且不含星号',
    savedInner.includes('两个工作日') && savedInner.includes('&lt;div&gt;') && !savedInner.includes('*'))

  // 3. 合成原文：标记是普通字符；流内换行在元素树中只是文本，原生选择复制换行变空格
  const composed = page.locator('[data-testid="composed-text"]')
  const composedRaw = await composed.innerText()
  check('合成原文把 * 强调标记当普通字符显示', composedRaw.includes('*两个工作日*'))
  check('合成原文保留尖括号与实体字样', composedRaw.includes('<script>') && composedRaw.includes('&lt;div&gt;'))

  await page.evaluate(() => {
    const el = document.querySelector('[data-testid="composed-text"]')
    const range = document.createRange()
    range.selectNodeContents(el)
    const sel = window.getSelection()
    sel.removeAllRanges()
    sel.addRange(range)
    document.execCommand('copy')
  })
  const nativeClip = await page.evaluate(() => navigator.clipboard.readText())
  check('原生选择复制合成原文：换行变为空格、星号仍是普通字符',
    !nativeClip.includes('\n') && nativeClip.includes('*两个工作日*')
      && nativeClip.replace(/\s+/g, ' ') === composedRaw.replace(/\s+/g, ' '),
    JSON.stringify(nativeClip))

  // 程序写入剪贴板（按钮）保留换行
  await page.click('[data-testid="copy-composed"]')
  const programClip = await page.evaluate(() => navigator.clipboard.readText())
  check('程序复制保留原始换行', programClip.includes('\n') && programClip === MARKUP)

  // 原文（pre-wrap）原生复制保留换行
  await page.evaluate(() => {
    const el = document.querySelector('[data-testid="source-text"]')
    const range = document.createRange()
    range.selectNodeContents(el)
    const sel = window.getSelection()
    sel.removeAllRanges()
    sel.addRange(range)
    document.execCommand('copy')
  })
  const sourceClip = await page.evaluate(() => navigator.clipboard.readText())
  check('原文区复制保留换行与全部特殊字符', sourceClip === SPECIAL_SOURCE)

  // 4. 重新打开页面：保存的版本仍在，且与预览节点分区
  await page.reload()
  await page.waitForSelector('[data-testid="checklist"]')
  await page.click('text=详情/查验')
  await page.waitForSelector('[data-testid="saved-version"]')
  const reopenedSource = await page.locator('[data-testid="saved-version"] [data-testid="version-source"]').innerText()
  check('重新打开后批注源文逐字一致', reopenedSource === MARKUP)
  check('保存节点与预览节点分栏（初始无预览）',
    (await page.locator('[data-testid="saved-version"]').count()) >= 1
      && (await page.locator('[data-testid="preview-version"]').count()) === 0)

  await page.fill('[data-testid="markup-input"]', '临时预览 *节点*')
  await page.selectOption('[data-testid="preview-rule"]', 'v2')
  await page.click('[data-testid="save-preview"]')
  await page.waitForSelector('[data-testid="preview-version"]')
  await page.reload()
  await page.click('text=详情/查验')
  await page.waitForSelector('[data-testid="preview-version"]')
  check('中断恢复后预览节点(origin=preview)与保存节点(origin=saved)可区分',
    (await page.locator('[data-testid="preview-version"]').count()) === 1
      && (await page.locator('[data-testid="saved-version"]').count()) >= 1)

  // 4b. 在重新打开的批注和原文中分别复制同一段含换行、尖括号和实体字样的文字，
  //     核对实际剪贴板内容与浏览器最终元素树，两处都能解释文字来源。
  const annotationClip = await page.evaluate(async () => {
    const btn = document.querySelector('[data-testid="copy-v1"]')
    btn.click()
    await new Promise((r) => setTimeout(r, 100))
    return navigator.clipboard.readText()
  })
  const sourceClip2 = await page.evaluate(async () => {
    document.querySelector('[data-testid="copy-source"]').click()
    await new Promise((r) => setTimeout(r, 100))
    return navigator.clipboard.readText()
  })
  // 批注剪贴板：来自 AST 摊平的 plain_text（无星号、列表项带 "- "）
  check('批注复制内容来自保存版本的 AST 摊平文本（标记已解释为格式，星号消失）',
    annotationClip.includes('两个工作日') && !annotationClip.includes('*')
      && annotationClip.includes('- 材料一：身份证'),
    JSON.stringify(annotationClip))
  // 原文剪贴板：来自 annotations.source_text 纯文本字段，逐字含换行与实体字样
  check('原文复制内容来自纯文本字段，逐字保留换行/尖括号/实体字样',
    sourceClip2 === SPECIAL_SOURCE && sourceClip2.includes('&lt;实体&gt;'))
  const finalTreeSource = await page.locator('[data-testid="source-text"]').evaluate((el) => el.outerHTML)
  const finalTreeAnnotation = await page.locator('[data-testid="saved-version"] .markup-view').first()
    .evaluate((el) => el.outerHTML)
  check('最终元素树可区分两处来源：pre 文本节点 vs 白名单 p/ul/li/em 节点',
    finalTreeSource.startsWith('<pre') && finalTreeAnnotation.includes('<p')
      && finalTreeAnnotation.includes('<em') && !finalTreeSource.includes('<em>'))

  // 5. 再次编辑：重复转换纯文本不会把文字提升成格式
  const plain = await page.locator('[data-testid="saved-version"] .markup-view').first().innerText()
  await page.fill('[data-testid="markup-input"]', plain)
  await page.click('[data-testid="local-preview"]')
  const reparseTree = await page.locator('[data-testid="local-preview-box"] .markup-view').first()
    .evaluate((el) => el.outerHTML)
  check('重复转换不会把文字提升为 em 格式', !reparseTree.includes('<em'), reparseTree)

  // 6. v2 新规则拒绝嵌套列表
  await page.fill('[data-testid="markup-input"]', '段落\n\n- 一级\n  - 二级嵌套')
  await page.click('[data-testid="save-btn"]')
  await page.waitForSelector('[data-testid="global-message"]')
  const errMsg = await page.locator('[data-testid="global-message"]').innerText()
  check('收紧后的保存拒绝嵌套列表', errMsg.includes('有限排版未通过新规则校验'), errMsg)

  // 取批注 id 供 API 场景
  const detail = await (await fetch(`${API}/annotations`, { headers: { 'X-Role': 'reviewer' } })).json()
  const aid = detail.items[0].id

  // 7. 两台设备无法在同一笔保存中完成：并发同修订号，后到者 409
  const cur = (await api(`/annotations/${aid}`, undefined, 'reviewer', 'GET')).payload.annotation.current_revision
  const [s1, s2] = await Promise.all([
    api(`/annotations/${aid}/save`, { markup: '并发保存 *甲*', expected_revision: cur }),
    api(`/annotations/${aid}/save`, { markup: '并发保存 *乙*', expected_revision: cur }),
  ])
  check('并发保存只有一笔成功，另一笔 409',
    [s1.status, s2.status].sort().join(',') === '200,409', `${s1.status},${s2.status}`)

  // 8. 签发与撤回并发：只认一份有效签发（找到当前 saved 版本号）
  const fullDetail = (await api(`/annotations/${aid}`, undefined, 'reviewer', 'GET')).payload
  const targetVersion = fullDetail.versions.filter((v) => v.origin === 'saved').at(-1).version_no
  const rev2 = fullDetail.annotation.current_revision
  const [p1, p2] = await Promise.all([
    api(`/annotations/${aid}/publish`, { version_no: targetVersion, expected_revision: rev2 }),
    api(`/annotations/${aid}/publish`, { version_no: targetVersion, expected_revision: rev2 }),
  ])
  check('并发签发只认一份有效签发',
    [p1.status, p2.status].sort().join(',') === '200,409', `${p1.status},${p2.status}`)

  // 9. 两家独立获准门店的不同 v1 排版：一家带凭据，一家仅展示
  await page.selectOption('[data-testid="deliver-store"]', 'store-a')
  await page.selectOption('[data-testid="deliver-rule"]', 'v1')
  await page.check('[data-testid="deliver-evidence"]')
  await page.fill('[data-testid="deliver-markup"]', '门店甲版本\n\n- 承诺*两日*处理\n  - 嵌套说明（旧规则允许）')
  await page.click('[data-testid="deliver-btn"]')
  await page.waitForSelector('[data-testid="delivery-table"] tbody tr')
  await page.uncheck('[data-testid="deliver-evidence"]')
  await page.selectOption('[data-testid="deliver-store"]', 'store-b')
  await page.fill('[data-testid="deliver-markup"]', '门店乙版本\n\n- 承诺*三日*处理\n- 口径不同')
  await page.click('[data-testid="deliver-btn"]')
  await page.waitForTimeout(300)
  const deliveryTexts = await page.locator('[data-testid="delivery-table"] tbody tr').allInnerTexts()
  check('两份不同门店排版均已展示', deliveryTexts.some((t) => t.includes('store-a'))
    && deliveryTexts.some((t) => t.includes('store-b')))
  check('门店甲显示凭据已收、门店乙待补凭据',
    deliveryTexts.some((t) => t.includes('凭据已收')) && deliveryTexts.some((t) => t.includes('待补凭据')))
  const nestedDelivered = await page.locator('[data-testid="delivery-table"]').innerText()
  check('v1 旧规则下嵌套列表被接受并渲染', nestedDelivered.includes('嵌套说明'))
  await page.click('[data-testid="mark-evidence"]')
  await page.waitForTimeout(300)
  check('中心可登记第二家交付凭据（补证权保留）',
    !(await page.locator('[data-testid="delivery-table"]').innerText()).includes('待补凭据'))

  // 9b. 用一个未曾预览的无害嵌套样例重演两家门店当时的规则（均为 v1），
  //     分别核对浏览器呈现的文字和元素。
  const storeNested = {
    'store-a': '门店甲嵌套样例\n\n- 外层甲\n  - 内层甲 *重点甲*\n  - 同层甲',
    'store-b': '门店乙嵌套样例\n\n- 外层乙\n  - 内层乙 *重点乙*\n  - 同层乙',
  }
  for (const [sid, markup] of Object.entries(storeNested)) {
    const r = await api(`/annotations/${aid}/deliver`, {
      version_no: targetVersion, store_id: sid, markup, rule: 'v1', evidence: false,
    })
    check(`${sid} 未预览嵌套样例按当时 v1 规则交付成功`, r.status === 200, r.payload)
  }
  await page.reload()
  await page.click('text=详情/查验')
  await page.waitForSelector('[data-testid="delivery-table"]')
  const rows = await page.locator('[data-testid="delivery-table"] tbody tr').all()
  const perStore = []
  for (const row of rows) {
    perStore.push({
      store: (await row.locator('td').nth(1).innerText()).trim(),
      text: await row.locator('.markup-view').innerText(),
      tree: await row.locator('.markup-view').evaluate((el) => el.outerHTML),
    })
  }
  for (const [sid, word] of [['store-a', '重点甲'], ['store-b', '重点乙']]) {
    const found = perStore.find((x) => x.store === sid && x.text.includes(word))
    check(`${sid} 浏览器呈现嵌套文字（${word}）`, !!found, JSON.stringify(perStore.map((p) => p.store)))
    check(`${sid} 元素树含嵌套 ul 与 em，且无 script`,
      found && found.tree.includes('<ul') && found.tree.includes('<em') && !found.tree.includes('<script'))
  }

  // 10. 离线培训席：一笔实际办结咨询使用了将撤回的段落
  const segment = '我们承诺两个工作日内处理，尖括号 <script> 仅作字符。'
  const use = await api(`/annotations/${aid}/offline-uses`, {
    version_no: targetVersion, consultation_id: 'C-2002', seat_id: 'seat-t1',
    store_id: 'store-b', segment_text: segment, closed: true,
  })
  check('离线办结咨询已登记', use.status === 200)
  await api(`/annotations/${aid}/training-handover`, { version_no: targetVersion, seat_id: 'seat-t1' })

  // 11. UI 撤回单段（prompt 输入段落原文）
  dialogResponse = segment
  await page.click('[data-testid="withdraw-btn"]')
  await page.waitForTimeout(400)
  await page.click('[data-testid="load-report"]')
  await page.waitForSelector('[data-testid="reconnect-report"]')
  const report = await page.locator('[data-testid="reconnect-report"]').innerText()
  check('复联回查指出实际展示过被撤部分的咨询 C-2002', report.includes('C-2002'), report)
  check('回查报告给出责任人和联系客户动作', report.includes('复核专员') && report.includes('联系客户'))
  const evidenceSummary = await page.locator('[data-testid="evidence-summary"]').innerText()
  // 嵌套样例的两次交付未带凭据，报告应正确列出待补凭据门店，而不是误报"无"。
  const reportApi = (await api(`/annotations/${aid}/reconnect-report`, undefined, 'reviewer', 'GET')).payload
  const expectedPending = reportApi.stores_without_evidence
  check('报告正确解释已交付凭据情况（待补门店与服务端一致）',
    expectedPending.length >= 1
      && expectedPending.every((s) => evidenceSummary.includes(s))
      && evidenceSummary.includes('缺凭据门店'),
    JSON.stringify({ evidenceSummary, expectedPending }))

  // 12. 复联处置：指定公开稿 / 退回冲突片段
  await page.click('[data-testid="return-fragment"]')
  dialogResponse = '门店乙承诺三日口径冲突片段'
  await page.waitForTimeout(300)
  const msg2 = await page.locator('[data-testid="global-message"]').innerText()
  check('冲突片段可退回核查', msg2.includes('冲突片段已退回核查'), msg2)

  // 13. 未预览无害嵌套样例重演：v1 接受、v2 收紧；且不生成批注节点
  const beforeCount = await page.locator('[data-testid="saved-version"]').count()
  await page.fill('[data-testid="replay-input"]', NESTED_UNSEEN)
  await page.selectOption('[data-testid="replay-rule"]', 'v1')
  await page.click('[data-testid="replay-btn"]')
  await page.waitForSelector('[data-testid="replay-result"]')
  const replayV1 = await page.locator('[data-testid="replay-result"]').innerText()
  check('未预览嵌套样例按 v1 重演通过', replayV1.includes('通过'), replayV1)
  await page.selectOption('[data-testid="replay-rule"]', 'v2')
  await page.click('[data-testid="replay-btn"]')
  await page.waitForTimeout(300)
  const replayV2 = await page.locator('[data-testid="replay-result"]').innerText()
  check('同样例按 v2 重演被收紧拒绝', replayV2.includes('被收紧拒绝') && replayV2.includes('嵌套'))
  const afterCount = await page.locator('[data-testid="saved-version"]').count()
  check('重演不生成批注节点、训练原文不被改成节点', beforeCount === afterCount)

  // 14. 角色隔离：普通坐席只看仍批准文字
  await page.click('[data-testid="role-switch"]')
  await page.waitForTimeout(300)
  await page.click('text=详情/查验')
  await page.waitForTimeout(300)
  check('普通坐席看不到撤回按钮',
    (await page.locator('[data-testid="withdraw-btn"]').count()) === 0)
  check('普通坐席看不到含撤回段的版本',
    !(await page.content()).includes(segment))
  check('普通坐席仍可看到原文与仍批准的内容',
    (await page.locator('[data-testid="source-text"]').count()) === 1)

  // 15. 真实输入入口拒收批注节点
  const okInput = await api('/real-input', { text: '用户真实输入 &lt;x&gt;' })
  const badInput = await api('/real-input', { text: '*批注*', as_annotation: true })
  check('预测/训练只接受真实输入、拒绝批注节点',
    okInput.status === 200 && badInput.status === 422, `${okInput.status},${badInput.status}`)

  // 16. 复核清单回写与审计事件
  await page.click('[data-testid="role-switch"]')
  await page.waitForTimeout(300)
  await page.click('text=详情/查验')
  await page.waitForSelector('[data-testid="event-list"]')
  const events = await page.locator('[data-testid="event-list"]').innerText()
  check('审计事件可查验曾经签发/撤回/交付/重演',
    ['publish', 'withdraw', 'deliver', 'replay', 'preview'].every((a) => events.includes(a)),
    events)
  const checklistHtml = await page.locator('[data-testid="checklist"]').innerText()
  check('复核清单回写撤回段与交付信息', checklistHtml.includes('退费口径批注') && checklistHtml.includes('conflict'))

  await browser.close()
  const failed = results.filter((r) => !r.ok)
  console.log(`\n浏览器验证：通过 ${results.length - failed.length}/${results.length}`)
  if (failed.length) process.exit(1)
})().catch((e) => { console.error(e); process.exit(1) })
