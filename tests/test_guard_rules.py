#!/usr/bin/env python3
"""규칙 보호 훅(`harness/hooks/guard-rules.py`) 판정 시험: 주석 · 줄 이음이 쓰기 명령을 가리지 않는가.

훅을 subprocess 로 띄워 stdin 에 PreToolUse JSON 을 넣고 판정(통과 · ask)만 본다. 명령은 실행하지 않는다.
임시 폴더에 `git init` 한 가짜 하네스(공유 체크아웃 꼴)를 세션 root 로 준다.

    python3 -m unittest tests/test_guard_rules.py -v

다른 판(고치기 전 훅 등)을 재려면 `GUARD_RULES_HOOK=<경로>` 를 준다.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.environ.get("GUARD_RULES_HOOK") or os.path.join(ROOT, "harness", "hooks", "guard-rules.py")
SED = "sed -i '' 's/a/b/' plugins/example/scripts/guard-push.py"


def run_hook(tool, tool_input, root):
    """판정 또는 None."""
    payload = {"tool_name": tool, "cwd": root, "tool_input": tool_input}
    env = dict(os.environ, CLAUDE_PROJECT_DIR=root)
    p = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True,
                       text=True, env=env, timeout=30)
    if p.returncode != 0 or p.stderr.strip():
        raise AssertionError(f"훅이 깨졌다 rc={p.returncode}: {p.stderr.strip()[:300]}")
    if not p.stdout.strip():
        return None
    return json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"]


class GuardRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = os.path.realpath(tempfile.mkdtemp(prefix="guard-rules-test-"))
        subprocess.run(["git", "-C", cls.root, "init", "-q", "-b", "main"], check=True, capture_output=True)
        for rel in ("CLAUDE.md", "harness.json", "plugins/example/scripts/guard-push.py", "docs/note.md"):
            full = os.path.join(cls.root, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write("{}\n" if rel.endswith(".json") else "x\n")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def bash(self, command):
        return run_hook("Bash", {"command": command}, self.root)

    # ── 대조: 주석 없는 쓰기는 묻는다 ──
    def test_01_plain_writes_ask(self):
        for cmd in ("echo x >> CLAUDE.md", "rm harness.json", SED):
            self.assertEqual(self.bash(cmd), "ask", cmd)

    def test_02_edit_tool_asks(self):
        path = os.path.join(self.root, "CLAUDE.md")
        self.assertEqual(run_hook("Write", {"file_path": path, "content": "y"}, self.root), "ask")

    # ── 주석이 다음 줄을 가리지 않는다 ──
    def test_10_comment_line_then_redirect_asks(self):
        self.assertEqual(self.bash("# 메모\necho x >> CLAUDE.md"), "ask")

    def test_11_comment_line_then_rm_asks(self):
        self.assertEqual(self.bash("# 정리\nrm harness.json"), "ask")

    def test_12_comment_line_then_sed_asks(self):
        self.assertEqual(self.bash("# 고침\n" + SED), "ask")

    def test_13_trailing_comment_then_write_asks(self):
        self.assertEqual(self.bash("ls # 메모\nrm harness.json"), "ask")
        self.assertEqual(self.bash("echo a#b; rm harness.json"), "ask")

    def test_14_line_continuation_asks(self):
        self.assertEqual(self.bash("rm \\\nharness.json"), "ask")
        self.assertEqual(self.bash("echo x \\\n>> CLAUDE.md"), "ask")

    def test_15_comment_in_other_places(self):
        for cmd in ("sh -c '# 메모\nrm harness.json'", "# see <<E\nrm harness.json", "# don't\nrm harness.json",
                    "echo \"$(echo \"a # b\")\"; rm harness.json",
                    "# 메모\npython3 -c 'open(\"CLAUDE.md\",\"w\").write(\"x\")'"):
            self.assertEqual(self.bash(cmd), "ask", cmd)

    def test_16_multiline_inline_code(self):
        self.assertEqual(self.bash("python3 -c 'import os\nos.remove(\"harness.json\")'"), "ask")
        self.assertIsNone(self.bash("python3 -c 'import json\nprint(json.load(open(\"harness.json\")))'"))

    # ── 셋째 검토에서 나온 것: 따옴표를 틀리게 읽어 뒤 줄이 가려지던 두 꼴 ──
    def test_17_escaped_dollar_is_not_ansi_quote(self):
        self.assertEqual(self.bash("echo \\$'a\\'\nrm CLAUDE.md"), "ask")
        self.assertEqual(self.bash("echo $$'a\\'\nrm CLAUDE.md"), "ask")

    def test_18_quote_state_carries_into_heredoc_line(self):
        head = "git commit -q -m \"fix\ncloses #1\" && cat >> docs/note.md <<'EOF'\n- it's done\nEOF\n"
        self.assertEqual(self.bash(head + "rm CLAUDE.md # that's all"), "ask")
        self.assertIsNone(self.bash(head + "cat CLAUDE.md"))

    # ── 묻지 않는 것 ──
    def test_20_outside_protected_passes(self):
        self.assertIsNone(self.bash("# 메모\necho x >> docs/note.md"))
        self.assertIsNone(self.bash("rm docs/note.md"))

    def test_21_reads_pass(self):
        self.assertIsNone(self.bash("# 메모\ncat CLAUDE.md"))
        self.assertIsNone(self.bash("cat CLAUDE.md # 읽기만\nls plugins/"))

    def test_22_write_inside_comment_passes(self):
        self.assertIsNone(self.bash("ls # rm harness.json"))
        self.assertIsNone(self.bash("# echo x >> CLAUDE.md\nls"))

    def test_23_hash_that_is_not_a_comment(self):
        self.assertEqual(self.bash("echo \"# 메모\" >> CLAUDE.md"), "ask")
        self.assertEqual(self.bash("echo $# ${#x}; rm harness.json"), "ask")


if __name__ == "__main__":
    unittest.main()
