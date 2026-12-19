"""宿主 bridge 的 endpoint 契约：只收纯路径，查询串走第二个参数。

真机上「此刻」报 `Plugin bridge endpoint is invalid.`（4.3.20）就是因为页面把
`panel/state?role_id=…` 当成 endpoint 传进去——宿主 plugin_page_bridge.js 的
te() 遇到 ? # :// \\ 直接抛。这里把页面里真实的 call() 抽出来，配一个和宿主同样
严格的假 bridge 在 node 里跑，端点不合法就当场失败。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "views" / "panel" / "index.html"
NODE_CANDIDATES = [
    r"C:\Users\36328\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe",
]


def _node() -> str:
    for item in NODE_CANDIDATES:
        path = Path(item)
        if path.exists():
            return str(path)
    found = shutil.which("node")
    if found:
        return found
    raise unittest.SkipTest("本机没有 node，跳过硬契约检查")


def _extract_call() -> str:
    text = PAGE.read_text(encoding="utf-8")
    start = text.index("async function call(path, body) {")
    end = text.index("\n}\n", start) + 3
    return text[start:end]


HARNESS = r"""
const seen = [];
function invalid(ep) {
  if (typeof ep !== "string") return "not a string";
  if (ep.indexOf("\\") >= 0) return "backslash";
  if (ep.indexOf("://") >= 0) return "scheme";
  if (ep.indexOf("?") >= 0) return "query";
  if (ep.indexOf("#") >= 0) return "hash";
  return "";
}
const bridge = {
  async apiGet(endpoint, params) {
    const bad = invalid(endpoint);
    if (bad) throw new Error("Plugin bridge endpoint is invalid. (" + bad + ": " + endpoint + ")");
    seen.push({ method: "GET", endpoint: endpoint, params: params || null });
    return { status: "ok", data: { ok: true } };
  },
  async apiPost(endpoint, body) {
    const bad = invalid(endpoint);
    if (bad) throw new Error("Plugin bridge endpoint is invalid. (" + bad + ": " + endpoint + ")");
    seen.push({ method: "POST", endpoint: endpoint, body: body || null });
    return { status: "ok", data: { ok: true } };
  },
};
function isObj(v) { return v !== null && typeof v === "object"; }
%CALL%
(async () => {
  await call("bootstrap");
  await call("state" + "?role_id=10001&user_id=20002");
  await call("relations" + "?role_id=10001&q=%E5%A8%9C&sort=affection&offset=50&limit=50&all=1");
  await call("expression" + "?role_id=1&q=a+b&kind=chat&offset=0");
  await call("settings/reset", { key: "mood_enabled" });
  console.log(JSON.stringify(seen));
})().catch(function (e) { console.error("FAIL " + e.message); process.exit(3); });
"""


class CallEndpointContractTest(unittest.TestCase):
    def _run(self):
        if not PAGE.exists():
            self.skipTest("没有页面文件")
        script = HARNESS.replace("%CALL%", _extract_call())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "harness.mjs"
            path.write_text(script, encoding="utf-8")
            proc = subprocess.run(
                [_node(), str(path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_query_string_becomes_params(self):
        seen = self._run()
        state = [row for row in seen if row["endpoint"].endswith("/state") and row["method"] == "GET"]
        self.assertEqual(len(state), 1, seen)
        self.assertEqual(state[0]["endpoint"], "panel/state")
        self.assertEqual(state[0]["params"], {"role_id": "10001", "user_id": "20002"})

    def test_percent_encoded_and_repeated_params(self):
        seen = self._run()
        rel = [row for row in seen if row["endpoint"].endswith("/relations")][0]
        self.assertEqual(rel["endpoint"], "panel/relations")
        self.assertEqual(rel["params"]["q"], "\u5a1c")
        self.assertEqual(rel["params"]["all"], "1")
        expr = [row for row in seen if row["endpoint"].endswith("/expression")][0]
        self.assertEqual(expr["params"]["q"], "a b")

    def test_plain_path_still_works(self):
        seen = self._run()
        boot = [row for row in seen if row["endpoint"] == "panel/bootstrap"][0]
        self.assertIsNone(boot["params"])

    def test_post_body_untouched(self):
        seen = self._run()
        post = [row for row in seen if row["method"] == "POST"][0]
        self.assertEqual(post["endpoint"], "panel/settings/reset")
        self.assertEqual(post["body"], {"key": "mood_enabled"})


class PageSourceGuardTest(unittest.TestCase):
    def test_no_query_passed_into_api_get(self):
        text = PAGE.read_text(encoding="utf-8")
        self.assertNotIn('apiGet("panel/" + path)', text)
        self.assertIn("bridge.apiGet(endpoint, params)", text)

    def test_query_split_documented(self):
        text = PAGE.read_text(encoding="utf-8")
        self.assertIn("Plugin bridge endpoint is invalid", text)
        self.assertIn('endpoint.indexOf("?")', text)


if __name__ == "__main__":
    unittest.main()
