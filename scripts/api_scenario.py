"""批注复核子系统端到端 API 场景验证（urllib，无第三方依赖）。"""
import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api/annotation"
PASS, FAIL = [], []


def call(method, path, body=None, role="reviewer", expect=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Role", role)
    try:
        with urllib.request.urlopen(req) as resp:
            payload = json.loads(resp.read().decode())
            code = resp.status
    except urllib.error.HTTPError as e:
        code = e.code
        payload = json.loads(e.read().decode())
    check = expect is None or code == expect
    (PASS if check else FAIL).append(f"{method} {path} -> {code}" + ("" if check else f" 期望 {expect}"))
    return code, payload


def assert_true(name, cond, detail=""):
    (PASS if cond else FAIL).append(name + ("" if cond else f" 失败：{detail}"))


# 1. 建立批注：原文含换行、尖括号、实体字样，永远按纯文本保存
src = "客服原文第一行\n第二行含 <b>标记</b> 与 &lt;实体&gt; 字样\n\n空行后的段落"
code, ann = call("POST", "/annotations", {"title": "退费批注单", "source_text": src})
aid = ann["id"]
code, detail = call("GET", f"/annotations/{aid}")
assert_true("原文按纯文本原样保存", detail["annotation"]["source_text"] == src)

# 2. 保存合法 v2 批注（段落/强调/一级列表）
markup = "我们承诺*两个工作日*内处理。\n\n- 材料一：身份证\n- 材料二：退费申请\n\n注意：&lt;script&gt; 仅作字符展示"
code, saved = call("POST", f"/annotations/{aid}/save", {"markup": markup})
v_saved = saved["version_no"]
assert_true("合法批注保存成功", code == 200 and saved["origin"] == "saved")

# 3. v2 拒绝嵌套列表
bad = "段落\n\n- 一级\n  - 二级嵌套"
code, rejected = call("POST", f"/annotations/{aid}/save", {"markup": bad}, expect=422)
assert_true("新规则拒绝嵌套列表", code == 422)

# 4. 预览节点与保存节点可区分（origin / preview_key）
code, pv = call("POST", f"/annotations/{aid}/preview",
                {"markup": "预览稿 *强调*", "rule": "v2", "preview_key": "draft-001"})
code, detail = call("GET", f"/annotations/{aid}")
origins = {(v["origin"], v["preview_key"]) for v in detail["versions"]}
assert_true("预览节点带 preview_key，保存节点为 saved",
            ("preview", "draft-001") in origins and ("saved", None) in origins)

# 5. 并发：签发与撤回同时提交，只认一份有效签发（串行事务 + 修订号）
code, pub = call("POST", f"/annotations/{aid}/publish",
                 {"version_no": v_saved, "expected_revision": detail["annotation"]["current_revision"]})
stale_rev = detail["annotation"]["current_revision"]
code2, conflict = call("POST", f"/annotations/{aid}/publish",
                       {"version_no": v_saved, "expected_revision": stale_rev}, expect=409)
assert_true("陈旧修订号签发被拒（409）", code2 == 409, conflict)

# 6. 两家独立获准门店各自交付不同的 v1 有限排版；只有一家上传凭据
markup_a = "门店甲版本\n\n- 承诺*两日*处理\n  - 含嵌套说明（旧规则允许）"
markup_b = "门店乙版本\n\n- 承诺*三日*处理\n- 口径不同"
code, da = call("POST", f"/annotations/{aid}/deliver",
                {"version_no": v_saved, "store_id": "store-a", "device_id": "dev-a1",
                 "markup": markup_a, "rule": "v1", "evidence": True})
code, db_ = call("POST", f"/annotations/{aid}/deliver",
                 {"version_no": v_saved, "store_id": "store-b", "device_id": "dev-b1",
                  "markup": markup_b, "rule": "v1", "evidence": False})
forb, _ = call("POST", f"/annotations/{aid}/deliver",
               {"version_no": v_saved, "store_id": "store-x", "markup": "x", "rule": "v1"},
               expect=403)
assert_true("非获准门店被拒", forb == 403)

# 7. 离线培训席移交 + 一笔实际办结咨询使用了将被撤回的段落
call("POST", f"/annotations/{aid}/training-handover", {"version_no": v_saved, "seat_id": "seat-t1"})
seg = "我们承诺两个工作日内处理。"
code, use = call("POST", f"/annotations/{aid}/offline-uses",
                 {"version_no": v_saved, "consultation_id": "C-1001", "seat_id": "seat-t1",
                  "store_id": "store-b", "segment_text": seg, "closed": True})

# 8. 中心撤回该段；新规则同时收紧（保存接口已为 v2）
code, wd = call("POST", f"/annotations/{aid}/withdraw",
                {"version_no": v_saved, "segment_texts": [seg]})
assert_true("撤回成功并标记离线使用", wd["flagged_offline_uses"] >= 1, wd)

# 9. 复联回查报告：指出实际展示过被撤部分的咨询与责任人
code, report = call("GET", f"/annotations/{aid}/reconnect-report")
ids = {c["consultation_id"] for c in report["consultations_to_review"]}
assert_true("回查报告命中办结咨询 C-1001", "C-1001" in ids, report)
assert_true("报告指出缺凭据门店", report["stores_without_evidence"] == ["store-b"], report)

# 10. 旧规则重演：未预览过的无害嵌套样例，按 v1 解析，但不生成批注版本
unseen = "未曾预览的嵌套样例\n\n- 外层\n  - 内层 *重点*\n  - 同层"
before = len(call("GET", f"/annotations/{aid}")[1]["versions"])
code, replay = call("POST", f"/annotations/{aid}/replay", {"markup": unseen, "rule": "v1"})
after = len(call("GET", f"/annotations/{aid}")[1]["versions"])
assert_true("v1 重演接受嵌套且不产生批注节点", replay["parse"]["ok"] and before == after)
code, replay_v2 = call("POST", f"/annotations/{aid}/replay", {"markup": unseen, "rule": "v2"})
assert_true("同一样例按 v2 重演被收紧", not replay_v2["parse"]["ok"])

# 11. 角色隔离：普通坐席只看仍批准文字；部分撤回段落被剔除，其余文字仍可见
code, agent_view = call("GET", f"/annotations/{aid}", role="agent")
agent_texts = [t for v in agent_view["versions"] for t in [v["plain_text"]]]
assert_true("普通坐席看不到被撤段落",
            all(seg not in t for t in agent_texts), agent_texts)
assert_true("普通坐席仍可看到同版本未撤回的批准文字",
            any("材料一" in t or "实体字样" in t for t in agent_texts), agent_texts)
assert_true("普通坐席视角不含交付明细", agent_view["deliveries"] == [])
code_forbid, _ = call("POST", f"/annotations/{aid}/deliver",
                      {"version_no": v_saved, "store_id": "store-a", "markup": "x",
                       "rule": "v1"}, role="agent", expect=403)
assert_true("普通坐席不能登记门店交付", code_forbid == 403)

# 11b. 签发与撤回可能同时提交：只认一份有效签发/撤回，另一笔 409，最终状态自洽
_, ann2 = call("POST", "/annotations", {"title": "并发签发撤回单", "source_text": "原文A\n原文B"})
aid2 = ann2["id"]
_, sv2 = call("POST", f"/annotations/{aid2}/save",
              {"markup": "可撤回段落甲\n\n- 列表乙"})
v2no = sv2["version_no"]
rev = call("GET", f"/annotations/{aid2}")[1]["annotation"]["current_revision"]
import concurrent.futures as _cf
def _pub():
    return call("POST", f"/annotations/{aid2}/publish",
                {"version_no": v2no, "expected_revision": rev})
def _wd():
    return call("POST", f"/annotations/{aid2}/withdraw",
                {"version_no": v2no, "segment_texts": ["可撤回段落甲"],
                 "expected_revision": rev})
with _cf.ThreadPoolExecutor(2) as ex:
    r_pub, r_wd = list(ex.map(lambda f: f(), [_pub, _wd]))
codes = sorted([r_pub[0], r_wd[0]])
# 先到者胜：可能是签发 200/撤回 409，也可能是撤回 200/签发 409，二者都只认一份。
assert_true("签发与撤回并发时只有一笔生效", codes == [200, 409], codes)
winner = "publish" if r_pub[0] == 200 else "withdraw"
final = call("GET", f"/annotations/{aid2}")[1]["annotation"]
assert_true("并发后批注状态自洽（published 或 withdrawn 之一）",
            final["status"] in ("published", "withdrawn"), final)
assert_true("获胜动作与最终状态一致",
            (winner == "publish" and final["status"] == "published")
            or (winner == "withdraw" and final["status"] == "withdrawn"),
            (winner, final["status"]))
# 输家基于最新修订号重做必能成功（可恢复，不会两笔都丢）
latest_rev = final["current_revision"]
if winner == "publish":
    retry_code, _ = call("POST", f"/annotations/{aid2}/withdraw",
                         {"version_no": v2no, "segment_texts": ["可撤回段落甲"],
                          "expected_revision": latest_rev})
    assert_true("撤回方刷新修订号后可重做成功", retry_code == 200, retry_code)
else:
    retry_code, _ = call("POST", f"/annotations/{aid2}/publish",
                         {"version_no": v2no, "expected_revision": latest_rev})
    assert_true("撤回全胜后旧版本不能再签发（须另建新版本），规则自洽", retry_code == 409,
                retry_code)

# 12. 复联处置：乙门店版本退回核查；另建公开稿流程
code, rc = call("POST", f"/annotations/{aid}/reconnect",
                {"return_fragments": ["门店乙口径冲突片段"], "actor": "reviewer-1"})
assert_true("冲突片段可退回核查", rc["annotation"]["status"] == "conflict")

# 12b. 改发新版本后，曾经签发的排版仍可在详情中查验（版本与审计事件都保留）
_, v3 = call("POST", f"/annotations/{aid}/save",
             {"markup": "修订版承诺*三个工作日*处理。\n\n- 新材料清单"})
v3no = v3["version_no"]
call("POST", f"/annotations/{aid}/publish", {"version_no": v3no})
detail_after = call("GET", f"/annotations/{aid}")[1]
old_version = next(v for v in detail_after["versions"] if v["version_no"] == v_saved)
assert_true("曾经签发的旧排版仍保留源文与 AST",
            old_version["source_markup"] == markup and bool(old_version["ast"]),
            old_version)
publish_events = [e for e in detail_after["events"] if e["action"] == "publish"]
assert_true("审计事件记录了每一次签发（可追溯历史排版）",
            len(publish_events) >= 2, len(publish_events))

# 13. 预测/训练只认真实输入
code_in, ok_in = call("POST", "/real-input", {"text": "用户原话：我要退费 &lt;x&gt;"})
code_bad, bad_in = call("POST", "/real-input",
                        {"text": "*批注节点*", "as_annotation": True}, expect=422)
assert_true("真实输入被接收、批注节点被拒", ok_in["ok"] and code_bad == 422)

# 14. 复核清单回写
code, checklist = call("GET", "/checklist")
row = next(i for i in checklist["items"] if i["id"] == aid)
assert_true("复核清单含撤回/交付/待补凭据信息",
            row["withdrawn"] >= 1 and row["deliveries"] == 2 and "store-b" in row["pending_evidence_stores"],
            row)

print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
for f in FAIL:
    print("FAIL:", f)
raise SystemExit(1 if FAIL else 0)
