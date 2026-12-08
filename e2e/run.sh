#!/usr/bin/env bash
# 便捷运行：自动注入本地解压的 Chromium 依赖库路径。
set -euo pipefail
LIB_PATH="$(find "$HOME/chromelibs/root" -type d \( -name lib -o -name "aarch64-linux-gnu" \) 2>/dev/null | tr '\n' ':')"
export LD_LIBRARY_PATH="${LIB_PATH}${LD_LIBRARY_PATH:-}"
cd "$(dirname "$0")"
node e2e.js
