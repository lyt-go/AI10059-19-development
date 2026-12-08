"""跨语言一致性：Python 与 TypeScript 解析器对同一样例集必须产出相同 AST/纯文本/规范化结果。"""
import json
import subprocess
import sys

sys.path.insert(0, "/workspace/backend")
from app.annotation.markup import parse_markup as py_parse  # noqa: E402

SAMPLES = [
    # 中文 + 换行 + 尖括号 + 字符实体字样
    "第一段含*强调*与 <script>alert(1)</script> 实体 &lt;*x*&gt;\n\n- 项目一\n- 项目二 *粗*",
    # 多级嵌套（v1 接受 / v2 拒绝）
    "开头\n\n- 甲\n  - 嵌套项 *内*\n    - 三级\n- 乙\n\n结尾段",
    # 未闭合强调、空强调、单星号（v2 收紧场景）
    "未闭合 *强调 与 ** 空标记，*成对*保留",
    # 纯文本：重复转换不应被提升为格式
    "普通文字- 不是列表（无空格）\n第二行 &amp; &lt;div&gt; 中文",
    # 连续空行与缩进
    "\n\n- A\n\n\n- B *b*\n\n  缩进但非列表行\n",
    # 全角与混合空白
    "全角＊不是标记，只有 *半角星号* 生效，制表\t符保留",
]

driver = """
const { parseMarkup } = require('/tmp/markupjs/markup.js');
const samples = JSON.parse(process.argv[1]);
const rules = ['v1', 'v2'];
const out = [];
for (const s of samples) for (const r of rules) {
  const p = parseMarkup(s, r);
  out.push({ rule: r, ast: p.ast, text: p.text, canonical: p.canonical, errors: p.errors });
}
console.log(JSON.stringify(out));
"""

ts_out = json.loads(subprocess.run(
    ["node", "-e", driver, json.dumps(SAMPLES, ensure_ascii=False)],
    capture_output=True, text=True, check=True).stdout)

fails = 0
idx = 0
for sample in SAMPLES:
    for rule in ("v1", "v2"):
        py = py_parse(sample, rule)
        ts = ts_out[idx]
        idx += 1
        for field in ("ast", "text", "canonical", "errors"):
            py_val = getattr(py, field)
            if py_val != ts[field]:
                fails += 1
                print(f"FAIL rule={rule} field={field}\n  sample={sample!r}\n  py={py_val!r}\n  ts={ts[field]!r}")
        # 幂等：规范化结果再次解析，AST 与 canonical 必须稳定
        again = py_parse(py.canonical, rule)
        if again.canonical != py.canonical:
            fails += 1
            print(f"FAIL idempotency rule={rule}: {py.canonical!r} -> {again.canonical!r}")
        # 防提升：对"本不含标记语法"的纯文本（无 *、无行首 "- "），重复转换不得出现格式节点
        plain_sample = "普通文字，含 &amp; 与 <b> 字符、中文和换行\n第二行内容"
        plain_parsed = py_parse(plain_sample, rule)
        reparse = py_parse(plain_parsed.text, rule)
        types = {n["type"] for n in reparse.ast}
        if "emphasis" in types or "list" in types:
            fails += 1
            print(f"FAIL promotion rule={rule}: 无标记纯文本再解析出现格式节点 {types}")
        if reparse.text != plain_sample:
            fails += 1
            print(f"FAIL text-loss rule={rule}: {plain_sample!r} -> {reparse.text!r}")

print(f"跨语言一致性样例 {len(SAMPLES)} 个 × 2 规则 × 4 字段 + 幂等/防提升校验："
      f"{'全部一致' if fails == 0 else f'{fails} 处不一致'}")
sys.exit(1 if fails else 0)
