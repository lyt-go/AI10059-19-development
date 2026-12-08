"""有限排版标记解析器（不含任何可执行内容）。

支持的产品声明格式只有三种：
  1. 段落（空行分隔的文本块）
  2. 强调（成对出现的 *...*，渲染为 <em>）
  3. 无序列表（行首 "- "，v1 允许缩进嵌套，v2 禁止嵌套）

解析结果为纯数据 AST，绝不产生 HTML 字符串；渲染端只能按节点名白名单
创建元素并把文本经转义后写入 textContent，因此 <script>、&、尖括号等
永远以普通字符呈现，不可能被提升为格式或可执行内容。

同一输入在同一规则版本下重复解析得到结构完全相同的 AST（幂等）：
解析器只认 * 与行首 "- "，原文里写死的 "<p>"、"&lt;*x*&gt;" 等字符
不会因为再次转换而变成段落/强调节点。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 规则版本：v1 = 门店交付时的旧规则；v2 = 收紧后的新预览规则。
RULE_V1 = "v1"
RULE_V2 = "v2"
CURRENT_RULE = RULE_V2

MAX_LIST_DEPTH_V1 = 3
MAX_LIST_DEPTH_V2 = 1
EMPHASIS_MIN = 1
EMPHASIS_MAX_V1 = 20
EMPHASIS_MAX_V2 = 12


@dataclass
class ParseResult:
    """一次解析的产物：AST、渲染纯文本、规范化源文以及错误清单。"""

    ast: list[dict[str, Any]]
    text: str
    canonical: str
    errors: list[str] = field(default_factory=list)
    rule: str = CURRENT_RULE

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "rule": self.rule,
            "ast": self.ast,
            "text": self.text,
            "canonical": self.canonical,
            "errors": self.errors,
        }


# ---------------------------------------------------------------------------
# 行内解析：只识别成对的 *强调*，其余全部作为 text 节点（原样保留）。
# ---------------------------------------------------------------------------
def parse_inline(source: str, rule: str, errors: list[str]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    buf: list[str] = []
    i = 0
    emphasis_count = 0
    max_emphasis = EMPHASIS_MAX_V1 if rule == RULE_V1 else EMPHASIS_MAX_V2

    def flush() -> None:
        if buf:
            nodes.append({"type": "text", "text": "".join(buf)})
            buf.clear()

    while i < len(source):
        ch = source[i]
        if ch != "*":
            buf.append(ch)
            i += 1
            continue
        # 找到下一个 *，中间至少一个字符且不能跨行（行内单元不跨行）。
        end = source.find("*", i + 1)
        if end == -1:
            if rule == RULE_V2:
                errors.append("存在未闭合的强调标记 *，新规则要求强调必须成对出现")
            buf.append(ch)
            i += 1
            continue
        inner = source[i + 1:end]
        if not inner or "\n" in inner:
            if rule == RULE_V2:
                errors.append("强调标记 ** 为空或跨段落，已按普通字符处理")
            buf.append(ch)
            i += 1
            continue
        if rule == RULE_V2 and ("*" in inner or inner != inner.strip()):
            errors.append("强调内容不允许嵌套标记或首尾留白，已按普通字符处理")
            buf.append(ch)
            i += 1
            continue
        emphasis_count += 1
        if emphasis_count > max_emphasis:
            errors.append(f"单段强调数量超过 {max_emphasis} 处的上限，多余标记按普通字符处理")
            buf.append(ch)
            i += 1
            continue
        flush()
        nodes.append({"type": "emphasis", "children": parse_inline(inner, rule, errors)}) \
            if rule == RULE_V1 else nodes.append(
            {"type": "emphasis", "children": [{"type": "text", "text": inner}]})
        i = end + 1
    flush()
    return nodes


def inline_text(nodes: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for node in nodes:
        if node["type"] == "text":
            parts.append(node["text"])
        else:
            parts.append(inline_text(node["children"]))
    return "".join(parts)


# ---------------------------------------------------------------------------
# 块级解析：段落与列表。列表缩进每 2 空格一级。
# ---------------------------------------------------------------------------
def _split_blocks(source: str):
    """切成 (缩进, 行内容) 序列；空行作为段落分隔标记 None。"""
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[tuple[int, str] | None] = []
    for raw in lines:
        if not raw.strip():
            blocks.append(None)
            continue
        stripped = raw.lstrip(" ")
        indent = len(raw) - len(stripped)
        blocks.append((indent, stripped))
    return blocks


def parse_markup(source: str, rule: str = CURRENT_RULE) -> ParseResult:
    """把有限排版源文解析为 AST。rule 决定使用哪一版产品规则。"""
    if rule not in (RULE_V1, RULE_V2):
        raise ValueError(f"未知规则版本：{rule}")
    errors: list[str] = []
    ast: list[dict[str, Any]] = []
    max_depth = MAX_LIST_DEPTH_V1 if rule == RULE_V1 else MAX_LIST_DEPTH_V2
    blocks = _split_blocks(source)

    paragraph: list[str] = []
    # 列表栈：元素为 (深度, list 节点)；嵌套 list 挂在父 item 的 children 里。
    list_stack: list[tuple[int, dict[str, Any]]] = []

    def flush_paragraph() -> None:
        if paragraph:
            text = "\n".join(paragraph).strip("\n")
            if text.strip():
                ast.append({"type": "paragraph", "children": parse_inline(text, rule, errors)})
            paragraph.clear()

    def close_lists() -> None:
        list_stack.clear()

    for block in blocks:
        if block is None:
            flush_paragraph()
            close_lists()
            continue
        indent, content = block
        is_item = content.startswith("- ")
        if is_item:
            flush_paragraph()
            depth = indent // 2 + 1
            if indent % 2 != 0:
                errors.append("列表缩进必须为 2 空格的整数倍，该行已按段落处理")
                paragraph.append(content)
                close_lists()
                continue
            if depth > max_depth:
                if rule == RULE_V2:
                    errors.append("新规则禁止嵌套列表（仅允许一级），该列表项已拒绝")
                else:
                    errors.append(f"列表嵌套超过 {max_depth} 级，超出部分已拒绝")
                continue
            item_content = content[2:].strip()
            item = {"type": "item", "children": parse_inline(item_content, rule, errors)}
            # 只弹严格更深的层；同深度 list 必须复用（同层第二项进同一 list）。
            while list_stack and list_stack[-1][0] > depth:
                list_stack.pop()
            if list_stack and list_stack[-1][0] == depth:
                target_list = list_stack[-1][1]
                target_list["children"].append(item)
            elif depth == 1:
                root_list: dict[str, Any] = {"type": "list", "children": [item]}
                ast.append(root_list)
                list_stack.append((1, root_list))
            else:
                parent_list = list_stack[-1][1]
                if not parent_list["children"]:
                    errors.append("嵌套列表缺少父级列表项，已提升到上一级")
                    parent_list["children"].append(item)
                    continue
                parent_item = parent_list["children"][-1]
                child_list: dict[str, Any] = {"type": "list", "children": [item]}
                parent_item.setdefault("children", []).append(child_list)
                list_stack.append((depth, child_list))
        else:
            if rule == RULE_V2 and list_stack:
                # v2：列表与段落之间必须由空行分隔
                errors.append("新规则要求列表与段落之间使用空行分隔，已按新段落处理")
                close_lists()
            if list_stack and rule == RULE_V1:
                close_lists()
            paragraph.append(content)
    flush_paragraph()

    text = render_plain_text(ast)
    canonical = render_canonical(ast)
    return ParseResult(ast=ast, text=text, canonical=canonical, errors=errors, rule=rule)


def render_plain_text(ast: list[dict[str, Any]]) -> str:
    """把 AST 摊平为纯文本：段落间空行，同组列表项单换行，保留全部文字。"""
    blocks: list[str] = []

    def emit_list(node: dict[str, Any], depth: int) -> list[str]:
        lines: list[str] = []
        for item in node["children"]:
            lines.append("  " * depth + "- " + inline_text(item["children"]))
            for child in item.get("children", []):
                if child["type"] == "list":
                    lines.extend(emit_list(child, depth + 1))
        return lines

    for node in ast:
        if node["type"] == "paragraph":
            blocks.append(inline_text(node["children"]))
        elif node["type"] == "list":
            blocks.append("\n".join(emit_list(node, 0)))
    return "\n\n".join(blocks)

def render_canonical(ast: list[dict[str, Any]]) -> str:
    """AST 反向序列化：用于幂等校验，重复转换不会新增格式。"""
    out: list[str] = []

    def walk_item(item: dict[str, Any], depth: int) -> None:
        out.append("  " * depth + "- " + _inline_canonical(item["children"]))
        for child in item.get("children", []):
            if child["type"] == "list":
                for sub in child["children"]:
                    walk_item(sub, depth + 1)

    for node in ast:
        if node["type"] == "paragraph":
            if out and out[-1] != "":
                out.append("")
            out.append(_inline_canonical(node["children"]))
            out.append("")
        elif node["type"] == "list":
            if out and out[-1] != "":
                out.append("")
            for item in node["children"]:
                walk_item(item, 0)
    return "\n".join(out).strip()


def _inline_canonical(nodes: list[dict[str, Any]]) -> str:
    """行内节点规范化：只处理 text/emphasis，块级节点（list）不得被包进强调。"""
    parts: list[str] = []
    for node in nodes:
        if node["type"] == "text":
            parts.append(node["text"])
        elif node["type"] == "emphasis":
            parts.append("*" + _inline_canonical(node["children"]) + "*")
    return "".join(parts)
