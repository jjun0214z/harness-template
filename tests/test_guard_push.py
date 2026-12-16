#!/usr/bin/env python3
"""push 가드(`harness/skeleton/plugin/scripts/guard-push.py`) 판정 시험.

훅을 subprocess 로 띄워 stdin 에 PreToolUse JSON 을 넣고 판정(통과 · ask · deny)을 본다.
실제 push 는 하지 않는다. 저장소가 필요한 경우는 임시 폴더에 `git init` 한다.

    python3 -m unittest tests/test_guard_push.py -v

다른 판(고치기 전 훅 등)을 재려면 `GUARD_PUSH_HOOK=<경로>` 를 준다.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "harness", "skeleton", "plugin", "scripts", "guard-push.py")
HOOK = os.environ.get("GUARD_PUSH_HOOK") or SOURCE
BT = chr(96)

CONFIG = {
    "owner_title": "주임님",
    "approve_env": "HARNESS_APPROVED_PUSH",
    "protected": ["CLAUDE.md", "harness/"],
    "repos": {
        "example-org/harness": {"harness": True, "base": "main", "ask": {}},
        "example-org/app": {"ask": {"prod": "상용 배포"}},
    },
}

# ── 새로 통과해야 하는 명령 (전에 묻던 오탐) ──────────────────────────
CAT_THEN_PYTHON = """cat > X.java <<'E'
class X { void f() { stack.push(1); } } // push 안 함
E
"$BUILD" --batch --project "$PWD" --run-tests --results Logs/r.xml; echo exit $?
python3 - <<'E'
import re
s = open('Logs/r.xml').read()
print(re.findall('result="(\\\\w+)"', s)[:3])
E
ls check/
"""
TOOL_ECHO = 'BUILD=/x/build-tool\n"$BUILD" --batch --quit; echo "push 안 함"'
ORCA_SEND = 'orca orchestration send --to orch --body "끝 보고: 시험 통과. push 안 함."'
PY_C_NO_PUSH = "python3 -c 'print(1)'; echo \"push 안 함\""
PY_C_PIPE_DATA = "cat x.json | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))'; echo \"push 안 함\""
CAT_ONLY = "cat > note.md <<'E'\ngit push origin main 은 오케스트레이터가 한다\nE\nls"

# ── 지켜야 하는 것 (회귀 금지) ───────────────────────────────────────
BASH_HEREDOC = "bash <<'E'\ngit push origin main\nE\n"
ECHO_SH = "echo \"git push origin main\" | sh"
PY_C_PUSH = "python3 -c 'import subprocess; subprocess.run([\"git\",\"push\"])'"
PY_HEREDOC_PUSH = "python3 - <<'E'\nimport os; os.system('git push')\nE\n"
CAT_PIPE_SH = "cat <<'E' | sh\ngit push origin main\nE\n"
GROUP_PIPE_SH = "{ cat <<'E'\ngit push origin main\nE\n} | sh"
PY_PIPE_CODE = "echo 'import os' | python3; echo push"
CAT_THEN_PY_PUSH = "cat > a.txt <<'E'\nx\nE\npython3 - <<'P'\nimport os; os.system('git push')\nP\n"

# ── 검토에서 나온 것: 모르면 묻는다 ──────────────────────
DEV_GROUP_SH = "{ cat > /tmp/../dev/stdout <<'E'\ngit push origin main\nE\n} | sh"
DEV_SLASHES = "cat > //dev/stdout <<'E'\npush\nE\nls | xargs -n1 echo"
PROC_FD = "( cat > /proc/self/fd/1 <<'E'\ngit push origin main\nE\n) | sh"
VAR_TARGET = "cat > \"$OUT\" <<'E'\npush\nE\nls | xargs -n1 echo"
GROUP_FILE = "{\ncat > f.txt <<'E'\npush\nE\n} | xargs -n1 echo"
FILE_THEN_XARGS = "cat > f.txt <<'E'\npush\nE\nls | xargs -n1 echo"          # 대조: 파일로만 가면 통과
MARK_BACKSLASH = "cat > NOTE_P.md <<'EOF'\n메모\nEOF\npython3 - <<\\P\nimport os; os.system(\"git push -f origin x\")\nP\n"
MARK_DASHED = "cat > NOTE_P.md <<'EOF'\n메모\nEOF\npython3 - <<'P-1'\nimport os; os.system(\"git push -f origin x\")\nP-1\n"
HERE_STRING_VAR = "X='import os'\npython3 - <<<\"$X\"; echo push"
ARGV_VAR = "python3 -c 'import sys,os; os.system(sys.argv[1])' \"$C\"; echo push"
SUBST_CODE = "python3 -c \"$(cat f.py)\"; echo push"
HEREDOC_VAR = "python3 - <<E\n$CODE\nE\necho push"
QUOTED_MARK_ONE_LINE = "python3 -c 'a = 1 <<E; b = 2'\ngit push -f origin x\n"
QUOTED_MARK_MULTI = "python3 -c 'import os\nx = 1 <<E\nos.system(\"git push -f origin x\")\n'"

# ── 재검토에서 나온 것 (G1): 파일로 가는 heredoc 조건을 더 좁힘 ─────────
BODY = "<<'E'\ngit push origin main\nE\n"
FOR_BLOCK = "for i in 1; do\ncat > f.txt " + BODY + "done 2>&1 | sh"
WHILE_BLOCK = "while true; do cat > f.txt >&2 " + BODY + "break; done 2>&1 | sh"
IF_BLOCK = "if true; then\ncat > f.txt >&2 " + BODY + "fi 2>&1 | sh"
CASE_BLOCK = "case x in\nx) cat > f.txt >&2 " + BODY + ";;\nesac 2>&1 | sh"
OTHER_REDIRECT = "cat > f.txt >&2 <<'E'\npush\nE\nls | xargs -n1 echo"
TEE_DEVICE = "tee /dev/stderr <<'E' > /dev/null\npush\nE\nls 2>&1 | xargs -n1 echo"
TEE_FILE = "tee f.txt <<'E' > /dev/null\npush\nE\nls | xargs -n1 echo"             # 대조: 통과
EXEC_FD = "exec 3> >(sh)\ncat > f.txt >&3 " + BODY

# ── 주석 · 줄 이음 (shellwords) ─────────────────────────────────────
COMMENT_LINE = "# 메모\ngit push -f origin x"
COMMENT_TAIL = "ls # 메모\ngit push -f origin x"
COMMENT_MIDWORD = "echo a#b; git push -f origin x"
COMMENT_ONLY = "ls # git push -f origin x"                                      # 주석은 실행되지 않는다: 통과
CONTINUED = "git \\\npush -f origin x"
CONTINUED_PY = "python3 \\\n - <<'P'\nimport os; os.system('git push')\nP\n"
HASH_IN_QUOTES = "echo \"# 메모\"; git push -f origin x"
HASH_PARAM = "echo $# ${#x}; git push -f origin x"

# ── 셋째 검토에서 나온 것: 따옴표를 틀리게 읽어 뒤 줄이 가려지던 두 꼴 ──
ESCAPED_DOLLAR_QUOTE = "echo \\$'a\\'\ngit push -f origin feat"
DOUBLE_DOLLAR_QUOTE = "echo $$'a\\'\ngit push -f origin feat"
QUOTE_CLOSES_BEFORE_HEREDOC = ("git commit -q -m \"fix\ncloses #1\" && cat >> notes.md <<'EOF'\n- it's done\nEOF\n"
                               "git push -f origin feat # that's all")
QUOTE_CLOSES_BEFORE_HEREDOC_OK = ("git commit -q -m \"fix\ncloses #1\" && cat >> notes.md <<'EOF'\n- it's done\nEOF\n"
                                  "echo \"push 안 함\"")
SHAKY_MULTILINE = "echo it\\'s; echo 'a\nb'; git push -f origin feat"

# ── 남는 오탐 (알고 남긴 것. 바뀌면 문서도 고친다) ─────────────────────
XARGS_WORD = 'ls Logs | xargs -n1 echo; echo "push 안 함"'
PY_HEREDOC_WORD = "python3 - <<'E'\nprint(\"push 안 함\")\nE\n"
BACKTICK_BODY = 'orca orchestration send --body "검증: ' + BT + "python3" + BT + ' 로 확인. push 안 함"'


def run_hook(command, cwd, plugin_root, extra=None):
    """(판정 또는 None, 이유)."""
    payload = {"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}}
    payload.update(extra or {})
    env = dict(os.environ, PLUGIN_ROOT=plugin_root)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    p = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True,
                       text=True, env=env, timeout=30)
    if p.returncode != 0 or p.stderr.strip():
        raise AssertionError(f"훅이 깨졌다 rc={p.returncode}: {p.stderr.strip()[:300]}")
    if not p.stdout.strip():
        return None, ""
    out = json.loads(p.stdout)["hookSpecificOutput"]
    return out["permissionDecision"], out["permissionDecisionReason"]


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True)


class GuardPushTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="guard-push-test-")
        cls.plugin = os.path.join(cls.tmp, "plugin")
        os.makedirs(cls.plugin)
        with open(os.path.join(cls.plugin, "config.json"), "w", encoding="utf-8") as f:
            json.dump(CONFIG, f, ensure_ascii=False)
        cls.plain = os.path.join(cls.tmp, "plain")          # git 저장소가 아닌 폴더
        os.makedirs(cls.plain)
        cls.harness = cls._repo("harness", "https://github.com/example-org/harness.git")
        cls.app = cls._repo("app", "git" + "@" + "github.com:example-org/app.git")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def _repo(cls, name, url):
        """원격 주소만 적힌 저장소. origin/main 은 첫 커밋을 가리키게만 해 둔다(통신 없음)."""
        path = os.path.join(cls.tmp, name)
        os.makedirs(path)
        git(path, "init", "-q", "-b", "main")
        git(path, "remote", "add", "origin", url)
        cls._commit(path, "README.md", "처음")
        git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
        return path

    @staticmethod
    def _commit(path, rel, text):
        full = os.path.join(path, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "a", encoding="utf-8") as f:
            f.write(text + "\n")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", text)

    def verdict(self, command, cwd=None, extra=None):
        return run_hook(command, cwd or self.plain, self.plugin, extra)

    def assert_pass(self, command, cwd=None):
        decision, reason = self.verdict(command, cwd)
        self.assertIsNone(decision, reason)

    def assert_ask(self, command, cwd=None, has=None, lacks=None):
        decision, reason = self.verdict(command, cwd)
        self.assertEqual(decision, "ask", reason)
        self.assertNotIn("\n", reason)
        if has:
            self.assertIn(has, reason)
        if lacks:
            self.assertNotIn(lacks, reason)

    # ── 회귀 금지 ──
    def test_01_force_push_denied(self):
        decision, reason = self.verdict("git push -f origin feat")
        self.assertEqual(decision, "deny", reason)

    def test_02_force_with_lease_and_plus_refspec_denied(self):
        self.assertEqual(self.verdict("git push --force-with-lease origin feat")[0], "deny")
        self.assertEqual(self.verdict("git push origin +feat")[0], "deny")

    def test_03_git_dash_c_variable_asks(self):
        self.assert_ask("git -C $R push origin feat", has="저장소를 알 수 없다")

    def test_04_cd_variable_asks(self):
        self.assert_ask("cd $R && git push origin feat", has="저장소를 알 수 없다")

    def test_05_bash_heredoc_push_asks(self):
        self.assert_ask(BASH_HEREDOC, has="`bash`", lacks="저장소를 알 수 없다")

    def test_06_echo_pipe_sh_asks(self):
        self.assert_ask(ECHO_SH, has="`sh`")

    def test_07_python_c_push_asks(self):
        self.assert_ask(PY_C_PUSH, has="`python3`", lacks="저장소를 알 수 없다")

    def test_08_python_heredoc_push_asks(self):
        self.assert_ask(PY_HEREDOC_PUSH, has="`python3`")

    def test_09_alias_asks(self):
        self.assert_ask("git -c alias.p=push p origin main", has="alias")

    def test_10_cat_heredoc_piped_to_sh_asks(self):
        self.assert_ask(CAT_PIPE_SH)
        self.assert_ask(GROUP_PIPE_SH)

    def test_11_python_fed_by_pipe_asks(self):
        self.assert_ask(PY_PIPE_CODE, has="알 수 없어")

    def test_12_python_heredoc_push_after_data_heredoc_asks(self):
        self.assert_ask(CAT_THEN_PY_PUSH, has="`python3`")

    def test_13_harness_main_with_rule_change_asks(self):
        self._commit(self.harness, "docs/a.md", "문서만")
        self.assert_pass("git push origin main", cwd=self.harness)        # 규칙 변경 없음: 지금과 같이 통과
        self._commit(self.harness, "CLAUDE.md", "규칙 고침")
        self.assert_ask("git push origin main", cwd=self.harness, has="CLAUDE.md")
        self.assert_ask(f"git -C {self.harness} push origin HEAD:main", has="규칙 변경")

    def test_14_plain_push_passes(self):
        self.assert_pass("git push origin feat", cwd=self.app)
        self.assert_pass("git push origin main")                          # 저장소 밖: 원격을 못 읽으면 평소 흐름

    def test_15_configured_branch_asks(self):
        self.assert_ask("git push origin HEAD:prod", cwd=self.app, has="상용 배포")

    def test_16_codex_denies_until_approved(self):
        codex = {"turn_id": "t1"}
        decision, reason = self.verdict("git -C $R push origin feat", extra=codex)
        self.assertEqual(decision, "deny", reason)
        self.assertIn("HARNESS_APPROVED_PUSH=1", reason)
        self.assertIsNone(self.verdict("HARNESS_APPROVED_PUSH=1 git -C $R push origin feat", extra=codex)[0])
        self.assertEqual(self.verdict("HARNESS_APPROVED_PUSH=1 git push -f origin feat", extra=codex)[0], "deny")

    # ── 검토에서 나온 것 ──
    def test_17_heredoc_to_device_is_not_data(self):
        self.assert_ask(DEV_GROUP_SH, has="`sh`")
        self.assert_ask(DEV_SLASHES, has="`xargs`")
        self.assert_ask(PROC_FD, has="`sh`")
        self.assert_ask(VAR_TARGET, has="`xargs`")

    def test_18_heredoc_inside_group_is_not_data(self):
        self.assert_ask(GROUP_FILE, has="`xargs`")
        self.assert_pass(FILE_THEN_XARGS)
        self.assert_pass(FILE_THEN_XARGS.replace("f.txt", '"$PWD/f.txt"'))    # 값을 아는 변수는 푼다

    def test_19_interpreter_heredoc_needs_exact_mark(self):
        self.assert_ask(MARK_BACKSLASH, has="`python3`")
        self.assert_ask(MARK_DASHED, has="`python3`")

    def test_26_interpreter_code_from_variable_asks(self):
        self.assert_ask(HERE_STRING_VAR, has="변수")
        self.assert_ask(ARGV_VAR, has="변수")
        self.assert_ask(SUBST_CODE, has="`python3`")
        self.assert_ask(HEREDOC_VAR, has="변수")

    def test_27_heredoc_mark_inside_quoted_code_asks(self):
        self.assertIn(self.verdict(QUOTED_MARK_ONE_LINE)[0], ("ask", "deny"))
        self.assertIn(self.verdict(QUOTED_MARK_MULTI)[0], ("ask", "deny"))

    def test_28_no_push_word_never_asks(self):
        self.assert_pass("python3 - <<\\P\nprint(1)\nP\n")
        self.assert_pass("python3 -c 'a = 1 <<E'\nls\n")
        self.assert_pass("echo \"unbalanced")

    # ── 새로 통과 ──
    def test_20_cat_heredoc_word_then_python_heredoc_passes(self):
        self.assert_pass(CAT_THEN_PYTHON)

    def test_21_tool_then_echo_word_passes(self):
        self.assert_pass(TOOL_ECHO)

    def test_22_orca_send_body_passes(self):
        self.assert_pass(ORCA_SEND)

    def test_23_python_c_without_push_passes(self):
        self.assert_pass(PY_C_NO_PUSH)
        self.assert_pass(PY_C_PIPE_DATA)

    def test_24_cat_heredoc_word_only_passes(self):
        self.assert_pass(CAT_ONLY)

    def test_43_push_inside_longer_word_passes(self):
        """오탐이었던 것: JSON 키 `push_block` 을 push 로 읽었다. 낱말 push 만 본다."""
        self.assert_pass("python3 - <<'EOF'\nimport json\nprint(json.dumps({\"kind\": \"push_block\"}))\nEOF\n")
        self.assert_pass("python3 -c 'print(\"push_block\")'")
        self.assert_pass("pushd /tmp && ls | xargs -n1 echo")
        self.assertEqual(self.verdict("git -C /x push --force")[0], "deny")
        self.assert_ask("G=foo; git -C $G push", has="저장소를 알 수 없다")
        self.assert_ask("python3 - <<'E'\nimport os; os.system('git push origin x')\nE\n", has="`python3`")

    def test_25_real_push_after_data_heredoc_still_judged(self):
        self.assertEqual(self.verdict(CAT_ONLY + "\ngit push -f origin feat")[0], "deny")
        self.assert_ask(CAT_ONLY + "\ngit -C $R push origin feat")

    # ── 남는 오탐 ──
    def test_30_known_false_positives_still_ask(self):
        self.assert_ask(XARGS_WORD, has="`xargs`", lacks="저장소를 알 수 없다")
        self.assert_ask(PY_HEREDOC_WORD, has="`python3`")
        self.assert_ask(BACKTICK_BODY, has="`python3`")

    # ── 재검토에서 나온 것 ──
    def test_31_heredoc_inside_block_is_not_data(self):
        for cmd in (FOR_BLOCK, WHILE_BLOCK, IF_BLOCK, CASE_BLOCK):
            self.assert_ask(cmd, has="`sh`")

    def test_32_heredoc_with_other_redirect_is_not_data(self):
        self.assert_ask(OTHER_REDIRECT, has="`xargs`")
        self.assert_ask(TEE_DEVICE, has="`xargs`")
        self.assert_pass(TEE_FILE)
        self.assert_ask(EXEC_FD, has="`sh`")

    # ── 주석 · 줄 이음 ──
    def test_33_comment_does_not_hide_next_line(self):
        for cmd in (COMMENT_LINE, COMMENT_TAIL, COMMENT_MIDWORD, HASH_IN_QUOTES, HASH_PARAM):
            self.assertEqual(self.verdict(cmd)[0], "deny", cmd)

    def test_37_comment_in_other_places(self):
        for cmd in ("sh -c '# 메모\ngit push -f origin x'", "# see <<E\ngit push -f origin x",
                    "echo \"$(echo \"a # b\")\"; git push -f origin x", "( cd /tmp # 메모\ngit push -f origin x )",
                    "X=$( # 메모\ngit push -f origin x )", "# don't\ngit push -f origin x",
                    "curl http://x/#frag; git push -f origin x", "a=x; echo ${a/ #/y}; git push -f origin x"):
            self.assertEqual(self.verdict(cmd)[0], "deny", cmd)

    def test_34_push_inside_comment_passes(self):
        self.assert_pass(COMMENT_ONLY)
        self.assert_pass("# git push -f origin x\nls")

    def test_35_line_continuation_is_joined(self):
        self.assertEqual(self.verdict(CONTINUED)[0], "deny")
        self.assert_ask(CONTINUED_PY, has="`python3`")

    def test_36_comment_does_not_reopen_reviewed_cases(self):
        for cmd in (DEV_GROUP_SH, MARK_BACKSLASH, HERE_STRING_VAR, SUBST_CODE, QUOTED_MARK_ONE_LINE):
            self.assertIn(self.verdict("# 메모\n" + cmd)[0], ("ask", "deny"), cmd)
        self.assert_pass("# 메모\n" + CAT_THEN_PYTHON)

    # ── 셋째 검토에서 나온 것 ──
    def test_38_escaped_dollar_is_not_ansi_quote(self):
        self.assertEqual(self.verdict(ESCAPED_DOLLAR_QUOTE)[0], "deny")
        self.assertEqual(self.verdict(DOUBLE_DOLLAR_QUOTE)[0], "deny")

    def test_39_quote_state_carries_into_heredoc_line(self):
        self.assertEqual(self.verdict(QUOTE_CLOSES_BEFORE_HEREDOC)[0], "deny")
        self.assert_pass(QUOTE_CLOSES_BEFORE_HEREDOC_OK)                 # 정상 명령이 「판정하지 못했다」로 묻지 않는다

    def test_42_shaky_quotes_with_multiline_string_ask(self):
        self.assertIn(self.verdict(SHAKY_MULTILINE)[0], ("ask", "deny"))
        self.assertIn(self.verdict("echo $'a\nb\'c'\ngit push -f origin feat")[0], ("ask", "deny"))

    # ── 두 벌 ──
    def test_40_generated_copies_match_source(self):
        copies = glob.glob(os.path.join(ROOT, "plugins", "*", "scripts", "guard-push.py"))
        if not copies:
            self.skipTest("생성된 플러그인 사본이 없다(템플릿 저장소 자체)")
        with open(SOURCE, encoding="utf-8") as f:
            source = f.read()
        for path in copies:
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), source, f"{path}: python3 harness/scripts/generate.py 를 다시 돌린다")

    def test_41_shellwords_copies_match(self):
        source = os.path.join(os.path.dirname(SOURCE), "shellwords.py")
        copies = glob.glob(os.path.join(ROOT, "plugins", "*", "scripts", "shellwords.py"))
        copies.append(os.path.join(ROOT, "harness", "hooks", "shellwords.py"))
        with open(source, encoding="utf-8") as f:
            text = f.read()
        for path in copies:
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), text, f"{path}: 원본({source})과 다르다")


if __name__ == "__main__":
    unittest.main()
