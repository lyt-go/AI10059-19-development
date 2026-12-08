# 真实浏览器端到端验证

使用 Playwright + Chromium，在真实浏览器里验证录入、保存、重新打开、再次编辑后的
文本与元素树、剪贴板实际内容、并发控制、双门店交付、撤回回查、角色隔离与历史规则重演。

## 依赖

- Playwright 安装在本目录（与前端工程隔离）：`npm i playwright`
- 本环境无 root，Chromium 的系统库通过下载 deb 并解压到 `~/chromelibs/root`，
  运行时经 `LD_LIBRARY_PATH` 加载（无需 sudo）。

## 运行

```bash
# 先启动后端（:8000）与前端 dev server（:5173）
export LD_LIBRARY_PATH=$(find ~/chromelibs/root -type d \( -name lib -o -name "aarch64-linux-gnu" \) | tr '\n' ':')
node e2e.js
```

测试会自行通过 API 准备数据，但建议在干净数据库上运行：
删除 `backend/runtime/annotation.sqlite3*` 后重启后端。

- `smoke.js`：Chromium 与剪贴板环境冒烟
- `e2e.js`：完整业务场景（46 项断言）
