/**
 * 有限排版 AST 的安全渲染：
 * - 节点类型白名单：paragraph / list / item / emphasis / text
 * - 文本一律写入 textContent（h() 字符串子节点即文本节点），
 *   尖括号与实体字样不会被解析成标签
 * - 不使用 v-html，任何源文字符都不可能提升为可执行内容
 */
import { defineComponent, h, type PropType, type VNode } from 'vue'

interface RenderNode {
  type: string
  text?: string
  children?: RenderNode[]
}

const TAG: Record<string, string> = {
  paragraph: 'p',
  list: 'ul',
  item: 'li',
  emphasis: 'em',
}

function renderNodes(nodes: RenderNode[]): VNode[] {
  return nodes.map((node) => {
    if (node.type === 'text') return (node.text ?? '') as unknown as VNode
    const tag = TAG[node.type]
    if (!tag) return '' as unknown as VNode
    return h(tag, { class: `mk-${node.type}` }, renderNodes(node.children ?? []))
  })
}

export default defineComponent({
  name: 'MarkupView',
  props: { ast: { type: Array as PropType<RenderNode[]>, required: true } },
  setup(props) {
    return () =>
      h('div', { class: 'markup-view', 'data-testid': 'markup-view' }, renderNodes(props.ast))
  },
})
