/**
 * 有限排版标记解析器（TypeScript 版，与后端 app/annotation/markup.py 同算法）。
 *
 * 产品声明的格式只有三种：段落、成对 *强调*、无序列表（v1 允许嵌套，v2 禁止）。
 * 输出纯数据 AST，渲染端只允许按节点类型白名单创建元素，文本一律走 textContent，
 * 因此尖括号、字符实体字样、<script> 等永远是普通字符。
 */
export type RuleVersion = 'v1' | 'v2'

export interface AstNode {
  type: 'paragraph' | 'list' | 'item' | 'emphasis' | 'text'
  text?: string
  children?: AstNode[]
}

export interface ParseResult {
  ok: boolean
  rule: RuleVersion
  ast: AstNode[]
  text: string
  canonical: string
  errors: string[]
}

const MAX_DEPTH: Record<RuleVersion, number> = { v1: 3, v2: 1 }
const MAX_EMPHASIS: Record<RuleVersion, number> = { v1: 20, v2: 12 }

function inlineText(nodes: AstNode[]): string {
  return nodes
    .map((n) => (n.type === 'text' ? n.text ?? '' : inlineText(n.children ?? [])))
    .join('')
}

function parseInline(source: string, rule: RuleVersion, errors: string[]): AstNode[] {
  const nodes: AstNode[] = []
  const buf: string[] = []
  let i = 0
  let emphasisCount = 0

  const flush = () => {
    if (buf.length) {
      nodes.push({ type: 'text', text: buf.join('') })
      buf.length = 0
    }
  }

  while (i < source.length) {
    const ch = source[i]
    if (ch !== '*') {
      buf.push(ch)
      i += 1
      continue
    }
    const end = source.indexOf('*', i + 1)
    if (end === -1) {
      if (rule === 'v2') errors.push('存在未闭合的强调标记 *，新规则要求强调必须成对出现')
      buf.push(ch)
      i += 1
      continue
    }
    const inner = source.slice(i + 1, end)
    if (!inner || inner.includes('\n')) {
      if (rule === 'v2') errors.push('强调标记 ** 为空或跨段落，已按普通字符处理')
      buf.push(ch)
      i += 1
      continue
    }
    if (rule === 'v2' && (inner.includes('*') || inner !== inner.trim())) {
      errors.push('强调内容不允许嵌套标记或首尾留白，已按普通字符处理')
      buf.push(ch)
      i += 1
      continue
    }
    emphasisCount += 1
    if (emphasisCount > MAX_EMPHASIS[rule]) {
      errors.push(`单段强调数量超过 ${MAX_EMPHASIS[rule]} 处的上限，多余标记按普通字符处理`)
      buf.push(ch)
      i += 1
      continue
    }
    flush()
    nodes.push({
      type: 'emphasis',
      children:
        rule === 'v1' ? parseInline(inner, rule, errors) : [{ type: 'text', text: inner }],
    })
    i = end + 1
  }
  flush()
  return nodes
}

function emitList(node: AstNode, depth: number): string[] {
  const lines: string[] = []
  for (const item of node.children ?? []) {
    lines.push(`${'  '.repeat(depth)}- ${inlineText(item.children ?? [])}`)
    for (const child of item.children ?? []) {
      if (child.type === 'list') lines.push(...emitList(child, depth + 1))
    }
  }
  return lines
}
export function renderPlainText(ast: AstNode[]): string {
  const blocks: string[] = []
  for (const node of ast) {
    if (node.type === 'paragraph') blocks.push(inlineText(node.children ?? []))
    else if (node.type === 'list') blocks.push(emitList(node, 0).join('\n'))
  }
  return blocks.join('\n\n')
}

function inlineCanonical(nodes: AstNode[]): string {
  // 只处理行内节点 text/emphasis；块级 list 节点不得被包进强调星号。
  return nodes
    .map((n) => {
      if (n.type === 'text') return n.text ?? ''
      if (n.type === 'emphasis') return `*${inlineCanonical(n.children ?? [])}*`
      return ''
    })
    .join('')
}

function renderCanonical(ast: AstNode[]): string {
  const out: string[] = []
  const walkItem = (item: AstNode, depth: number) => {
    out.push(`${'  '.repeat(depth)}- ${inlineCanonical(item.children ?? [])}`)
    for (const child of item.children ?? []) {
      if (child.type === 'list') {
        for (const sub of child.children ?? []) walkItem(sub, depth + 1)
      }
    }
  }
  for (const node of ast) {
    if (node.type === 'paragraph') {
      if (out.length && out[out.length - 1] !== '') out.push('')
      out.push(inlineCanonical(node.children ?? []))
      out.push('')
    } else if (node.type === 'list') {
      if (out.length && out[out.length - 1] !== '') out.push('')
      for (const item of node.children ?? []) walkItem(item, 0)
    }
  }
  return out.join('\n').trim()
}
export function parseMarkup(source: string, rule: RuleVersion = 'v2'): ParseResult {
  const errors: string[] = []
  const ast: AstNode[] = []
  const maxDepth = MAX_DEPTH[rule]
  const lines = source.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n')
  const blocks: Array<{ indent: number; content: string } | null> = []
  for (const raw of lines) {
    if (!raw.trim()) {
      blocks.push(null)
      continue
    }
    const content = raw.replace(/^ +/, '')
    blocks.push({ indent: raw.length - content.length, content })
  }

  const paragraph: string[] = []
  // 列表栈：元素为 [深度, list 节点]；嵌套 list 挂在父 item 的 children 里。
  const listStack: Array<[number, AstNode]> = []
  const flushParagraph = () => {
    const text = paragraph.join('\n').replace(/^\n+|\n+$/g, '')
    if (text.trim()) {
      ast.push({ type: 'paragraph', children: parseInline(text, rule, errors) })
    }
    paragraph.length = 0
  }

  for (const block of blocks) {
    if (block === null) {
      flushParagraph()
      listStack.length = 0
      continue
    }
    const { indent, content } = block
    if (content.startsWith('- ')) {
      flushParagraph()
      const depth = Math.floor(indent / 2) + 1
      if (indent % 2 !== 0) {
        errors.push('列表缩进必须为 2 空格的整数倍，该行已按段落处理')
        paragraph.push(content)
        listStack.length = 0
        continue
      }
      if (depth > maxDepth) {
        if (rule === 'v2') {
          errors.push('新规则禁止嵌套列表（仅允许一级），该列表项已拒绝')
        } else {
          errors.push(`列表嵌套超过 ${maxDepth} 级，超出部分已拒绝`)
        }
        continue
      }
      const itemContent = content.slice(2).trim()
      const item: AstNode = { type: 'item', children: parseInline(itemContent, rule, errors) }
      // 只弹严格更深的层；同深度 list 必须复用（同层第二项进同一 list）。
      while (listStack.length && listStack[listStack.length - 1][0] > depth) listStack.pop()
      if (listStack.length && listStack[listStack.length - 1][0] === depth) {
        listStack[listStack.length - 1][1].children!.push(item)
      } else if (depth === 1) {
        const rootList: AstNode = { type: 'list', children: [item] }
        ast.push(rootList)
        listStack.push([1, rootList])
      } else {
        const parentList = listStack[listStack.length - 1][1]
        if (!parentList.children!.length) {
          errors.push('嵌套列表缺少父级列表项，已提升到上一级')
          parentList.children!.push(item)
          continue
        }
        const parentItem = parentList.children![parentList.children!.length - 1]
        const childList: AstNode = { type: 'list', children: [item] }
        ;(parentItem.children ??= []).push(childList)
        listStack.push([depth, childList])
      }
    } else {
      if (rule === 'v2' && listStack.length) {
        errors.push('新规则要求列表与段落之间使用空行分隔，已按新段落处理')
        listStack.length = 0
      }
      if (rule === 'v1' && listStack.length) listStack.length = 0
      paragraph.push(content)
    }
  }
  flushParagraph()

  return {
    ok: errors.length === 0,
    rule,
    ast,
    text: renderPlainText(ast),
    canonical: renderCanonical(ast),
    errors,
  }
}
