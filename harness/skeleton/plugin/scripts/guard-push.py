#!/usr/bin/env python3
"""git push 가드 (PreToolUse, Bash). 설정은 같은 플러그인의 config.json(생성기가 harness.json 에서 만든다).

- 강제 push(--force · -f · --force-with-lease · +refspec): 막는다.
- config.json 의 ask 에 적힌 (저장소, 브랜치) 로 가는 push: 결정권자에게 묻는다.
- 하네스 저장소 기준 브랜치로 가는 push 에 규칙 파일 변경이 들어 있으면: 바뀐 파일 목록을 들고 묻는다.
- 그 밖의 push 는 평소 권한 흐름을 따른다.
- Codex 는 ask 를 지원하지 않아 승인 전에는 막고, 승인 환경변수를 붙인 재실행만 통과시킨다.
- 명령은 shellwords 로 읽는다(`cd X &&` · `sh -c` · `$(…)` · heredoc). push 하는 저장소를 알 수 없거나
  (변수 · `cd -`) 판정 중에 깨지면 통과시키지 않고 묻는다.
- 글을 코드로 돌리는 명령이 같이 있으면 묻는다. `sh`(인자 없음) · `xargs` · `parallel` 은 늘,
  언어 해석기(`python3 -` · `-c` · `node -e` …)는 **그 명령이 받는 코드 글**(인자 · heredoc 본문 · `<<<`)에
  push 가 있거나 무엇을 받는지 모를 때(파이프 · 파일 입력 · 변수/치환으로 받는 코드 · 구분자를 못 맞춘 heredoc)만.
- 파일로만 가는 heredoc(`cat > f <<'E'` · `tee`) 본문의 push 글자는 보지 않는다(그 파일을 뒤에 실행하는 것은 못 잡는다).
  장치(`/dev/` · `/proc/`) · 변수로 가는 것, 묶음 · 서브셸 · for/while/if/case 안, 따옴표 안, 구분자가 어긋난 것,
  다른 리다이렉트(`>&N` · `<`)가 섞인 것, `exec N>` 가 있는 명령은 파일로 가는 것으로 치지 않는다.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shellwords  # noqa: E402  같은 폴더


def plugin_root():
    return (os.environ.get("PLUGIN_ROOT") or os.environ.get("CLAUDE_PLUGIN_ROOT")
            or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load_config():
    try:
        with open(os.path.join(plugin_root(), "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


CFG = load_config()
OWNER = CFG.get("owner_title") or "결정권자"
APPROVE = CFG.get("approve_env") or "HARNESS_APPROVED_PUSH"
PROTECTED = tuple(CFG.get("protected") or ("CLAUDE.md", "AGENTS.md", ".claude/", ".codex/", "plugins/"))


def decide(decision, reason, data, approved=False):
    # Codex PreToolUse 는 permissionDecision=ask 를 지원하지 않는다(turn_id 로 구분).
    if decision == "ask" and data.get("turn_id"):
        if approved:
            sys.exit(0)
        decision = "deny"
        reason += f" {OWNER} 승인 뒤 명령 앞에 {APPROVE}=1 을 붙여 다시 실행한다."
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}, ensure_ascii=False))
    sys.exit(0)


def git_out(cwd, *args):
    try:
        return subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def repo_ids(url):
    """원격 URL 에서 ('조직/이름', '이름'). https · ssh · 로컬 경로 모두."""
    u = url.strip().rstrip("/").replace("\\", "/")
    if u.endswith(".git"):
        u = u[:-4]
    u = re.sub(r"^[^@/]+@([^:/]+):", r"\1/", u)
    parts = [p for p in u.split("/") if p]
    name = parts[-1] if parts else ""
    full = "/".join(parts[-2:]) if len(parts) >= 2 else name
    return full, name


def find_rule(url):
    """config 의 repos 중 이 원격에 맞는 것. 조직/이름이 먼저, 이름만은 그다음."""
    full, name = repo_ids(url)
    repos = CFG.get("repos") or {}
    if full in repos:
        return repos[full]
    for key, rule in repos.items():
        if key.split("/")[-1] == name:
            return rule
    return None


def is_rule_file(path):
    return any(path == p or (p.endswith("/") and path.startswith(p)) for p in PROTECTED)


def changed_rule_files(cwd, src, base):
    sha = git_out(cwd, "rev-parse", "--verify", "--quiet", f"{src}^{{commit}}")
    if not sha:
        return None
    try:
        out = subprocess.run(["git", "-C", cwd, "diff", "--name-only", f"origin/{base}...{sha}"],
                             capture_output=True, text=True, timeout=10)
    except Exception:
        return None
    if out.returncode != 0:
        return None
    return [f for f in out.stdout.splitlines() if is_rule_file(f)]


PUSH_VALUE_OPTS = {"--repo", "--receive-pack", "--exec", "--push-option", "-o", "--signed"}


def classify(rest):
    """push 뒤 인자 → (강제인가, 원격 이름, [(보낼 것, 받을 브랜치)])."""
    named, i, force = [], 0, False
    while i < len(rest):
        t = rest[i]
        if t == "--":
            named += rest[i + 1:]
            break
        if t.startswith("--"):
            opt, eq, _ = t.partition("=")
            if opt.startswith("--force") or opt in ("--mirror", "--prune"):
                force = True
            if opt in PUSH_VALUE_OPTS and not eq:
                i += 1
        elif t.startswith("-") and len(t) > 1:
            letters = t[1:]
            for j, ch in enumerate(letters):
                if ch == "f":
                    force = True
                if ch == "o":
                    if j == len(letters) - 1:
                        i += 1
                    break
        else:
            named.append(t)
        i += 1
    remote, refs = (named[0] if named else None), named[1:]
    if any(r.startswith("+") for r in refs):
        force = True
    pairs = [(r.split(":")[0], r.split(":")[-1].replace("refs/heads/", "")) for r in refs]
    return force, remote, pairs


LANGS = re.compile(r"^(python[0-9.]*|perl|ruby|node|php|osascript)$")
CODE_FLAGS = ("-c", "-e", "-E", "-r")


PUSH_WORD = re.compile(r"(?<![A-Za-z0-9_])push(?![A-Za-z0-9_])")   # push_block · pushd · git_push 는 다른 낱말


def has_word(text):
    return bool(PUSH_WORD.search(re.sub(r"['\"\\]", "", text)))   # pu''sh 처럼 끊어도 본다


def quote_states(line, q):
    """(글자 자리마다의 따옴표 상태, 줄 끝 상태). 상태는 None · 홑따옴표 · 큰따옴표."""
    states, i = [], 0
    while i < len(line):
        c = line[i]
        states.append(q)
        if c == "\\" and q != "'":
            states.append(q)
            i += 2
            continue
        if q is None and c in "'\"":
            q = c
        elif q == c:
            q = None
        i += 1
    return states, q


def lexed_marks(line):
    """그 줄에서 셸 낱말로 읽은 heredoc 구분자들. 읽지 못하면 None."""
    try:
        return [t for args, redirs, _, _ in shellwords.commands(line) for op, t in redirs if op == "<<"]
    except ValueError:
        return None


def read_heredocs(command, cwd):
    """([heredoc …], 읽은 것이 셸과 맞는가). shellwords.heredocs 와 같은 순서로 읽고 판정에 쓸 것을 붙인다.

    - inquote: 머리 줄의 `<<` 가 따옴표 안이다(셸은 heredoc 으로 안 볼 수 있다). 그 뒤로는 모두 그렇게 본다.
    - ok: 그 줄의 구분자가 셸 낱말로 읽은 것과 글자까지 같다(`<<\\P` · `<<'P-1'` 은 다르다).
    - data: 본문이 파일로만 간다(`data_doc`)."""
    docs, lines, i, q, unsure, consistent, marks_state = [], command.split("\n"), 0, None, False, True, None
    while i < len(lines):
        header, at = lines[i], i
        states, q_end = quote_states(header, q)
        found, marks_state = shellwords.heredoc_marks(header, marks_state)
        if "<<" in header:
            ok = lexed_marks(header) == [("-" if m.group(1) else "") + m.group(3) for m in found]
            consistent = consistent and ok
        i += 1
        for m in found:
            inquote = unsure or states[m.start()] is not None
            unsure = unsure or inquote
            body = []
            while i < len(lines) and (lines[i].lstrip("\t") if m.group(1) else lines[i]) != m.group(3):
                body.append(lines[i])
                i += 1
            docs.append({"header": header, "mark": m.group(3), "quoted": bool(m.group(2)), "body": "\n".join(body),
                         "closed": i < len(lines), "inquote": inquote, "ok": ok, "single": len(found) == 1,
                         "before": "\n".join(lines[:at + 1])})
            i += 1
        q = q_end
    if docs:
        try:                                      # `exec 3> >(sh)` 뒤의 `>&3` 은 어디로 갈지 모른다
            rewired = any(c[0] and os.path.basename(c[0][0]) == "exec" and c[1] for c in shellwords.commands(command))
        except ValueError:
            rewired = True
        for d in docs:
            d["data"] = not rewired and data_doc(d, cwd)
    return docs, consistent


def file_target(target, cwd):
    """리다이렉트 대상이 보통 파일인가. 변수 · 장치(`/dev/stdout` · `/proc/self/fd/1`)는 어디로 갈지 모른다."""
    target = re.sub(r"^\$(PWD|\{PWD\})(?=/|$)", lambda _: cwd or "/", target)      # 값을 아는 변수만 푼다
    target = re.sub(r"^\$(HOME|\{HOME\})(?=/|$)", "~", target)
    if not target or re.search(r"[$`()<>&|*?]", target):
        return False
    path = os.path.realpath(os.path.join(cwd or "/", os.path.expanduser(target)))
    return path == "/dev/null" or not path.startswith(("/dev/", "/proc/"))


BLOCK_OPEN = {"for", "while", "until", "if", "case", "select"}
BLOCK_CLOSE = {"done", "fi", "esac"}


def leading_keywords(args):
    """명령 머리에 붙은 제어 낱말들(`do` · `then` · `for` …). 그 뒤가 실제 명령이다."""
    out = []
    for a in args:
        if a not in shellwords.KEYWORDS and a not in BLOCK_OPEN and a not in BLOCK_CLOSE:
            break
        out.append(a)
    return out


def data_doc(doc, cwd):
    """본문이 파일로만 가는 heredoc 인가: `cat > f <<'E'` · `tee f <<'E' > /dev/null` 한 명령뿐. 모르면 False."""
    if doc["inquote"] or not (doc["ok"] and doc["single"] and doc["closed"]):
        return False
    if "`" in doc["header"] or "$(" in doc["header"]:
        return False
    if not doc["quoted"] and ("`" in doc["body"] or "$(" in doc["body"]):
        return False                              # 따옴표 없는 구분자: 본문의 치환을 셸이 실행한다
    try:
        cmds = shellwords.commands(doc["header"])
        before = shellwords.commands(doc["before"])
    except ValueError:
        return False
    if len(cmds) != 1 or cmds[0][2]:              # 파이프 · 다른 명령이 붙어 있으면 본문이 어디로 갈지 모른다
        return False
    raw, redirs = cmds[0][0], cmds[0][1]
    args, inner = shellwords.unwrap(raw)
    if inner is not None or not args or os.path.basename(args[0]) not in ("cat", "tee"):
        return False
    files = [a for a in args[1:] if not a.startswith("-")]
    if files and (os.path.basename(args[0]) == "cat" or not all(file_target(a, cwd) for a in files)):
        return False                              # cat 은 인자 없이, tee 는 보통 파일로만
    words = [a for c in before for a in c[0]]
    heads = [w for c in before for w in leading_keywords(c[0])]
    opened = sum(h in BLOCK_OPEN for h in heads) - sum(h in BLOCK_CLOSE for h in heads)
    if before[-1][3] > 0 or words.count("{") > words.count("}") or opened > 0 or any(a in shellwords.KEYWORDS for a in raw):
        return False                              # 묶음 · 서브셸 · for/while/if/case 안: 밖에서 파이프로 받을 수 있다
    if any(op not in (">", ">>", ">|", "<<") for op, _ in redirs):
        return False                              # `>&N` · `<` · `<( )` 따위가 섞이면 어디로 갈지 모른다
    outs = [t for op, t in redirs if op != "<<"]
    return bool(outs) and all(file_target(t, cwd) for t in outs)


def code_text(docs, command):
    """판정에 쓰는 글: 파일로만 가는 heredoc 본문은 뺀다."""
    return "\n".join([shellwords.strip_heredocs(command)] + [d["body"] for d in docs if not d["data"]])


def loose_marks(command):
    """홑따옴표 밖에 (`$` 가 있나, 백틱이 있나): 셸이 치환하는 글이 있는가."""
    text = shellwords.strip_heredocs(command)
    states, _ = quote_states(text, None)
    out = {c for c, s in zip(text, states) if s != "'" and c in "$`"}
    return "$" in out, "`" in out


def runner_reason(args, redirs, docs, consistent, command):
    """글을 코드로 돌리는 명령이 push 를 할 수 있으면 묻는 글, 아니면 None."""
    head = os.path.basename(args[0])
    apart = f"push 와 무관하면 `{head}` 부분을 따로 떼어 실행한다."
    if not LANGS.match(head):                     # sh · xargs · parallel: 들어오는 글을 다 알 수 없다
        return f"이 명령 안의 `{head}` 가 받은 글을 명령으로 돌려 push 를 할 수도 있어 확인한다(명령 글에 push 글자가 있다). {apart}"
    unknown = f"이 명령 안의 `{head}` 가 어떤 코드를 받는지 알 수 없어(파이프 · 파일 입력 · 읽지 못한 heredoc) push 를 할 수도 있어 확인한다. {apart}"
    varied = f"이 명령 안의 `{head}` 가 변수 · 치환으로 코드를 받아 무엇을 돌리는지 알 수 없어 push 를 할 수도 있어 확인한다. {apart}"
    code = list(args[1:]) + [t for op, t in redirs if op == "<<<"]
    marks = [t for op, t in redirs if op == "<<"]
    if marks:
        want = {m.lstrip("-") for m in marks}
        own = [d for d in docs if d["mark"] in want]
        if not consistent or want - {d["mark"] for d in own}:
            return unknown                        # 구분자를 글자까지 맞춰 찾지 못했다
        if any(not d["quoted"] and re.search(r"[$`]", d["body"]) for d in own):
            return varied
    elif len(code) == len(args) - 1 and not any(a in CODE_FLAGS for a in args[1:]):
        return unknown
    dollar, tick = loose_marks(command)
    if any((dollar and ("$" in c or " ( " in c)) or (tick and " ; " in c) for c in code):
        return varied
    code += [d["body"] for d in docs if d["inquote"] or (marks and not d["data"])]
    if any(has_word(c) for c in code):
        return (f"이 명령 안의 `{head}` 가 돌리는 코드 글에 push 가 보여 push 를 할 수도 있어 확인한다. "
                f"push 와 무관하면 그 글자를 빼거나 `{head}` 부분을 따로 떼어 실행한다.")
    return None


def judge(command, base_cwd, data, approved, docs, consistent):
    unknown = (f"push 하는 저장소를 알 수 없다(변수 · cd -). "
               f"경로를 그대로 적어 다시 실행하거나 {OWNER} 확인을 받는다.")
    for wheres, args, redirs in shellwords.walk(command, base_cwd):
        if shellwords.reads_stdin_as_code(args):
            reason = runner_reason(args, redirs, docs, consistent, command)
            if reason:
                decide("ask", reason, data, approved)
        if args and os.path.basename(args[0]) in ("git", "git.exe") and any("alias." in a for a in args):
            decide("ask", f"git alias 설정이 들어 있어 어떤 명령이 push 가 되는지 알 수 없다. {OWNER} 확인을 받는다.",
                   data, approved)
        for where in wheres:
            hit = shellwords.git(where or base_cwd, args)
            if not hit:
                continue
            cwd, sub, rest = hit
            if sub == "subtree" and "push" in rest:
                rest = rest[rest.index("push") + 1:]
            elif sub != "push":
                continue
            if where is None or cwd is None:
                decide("ask", unknown, data, approved)
            configs = [args[k + 1] for k in range(len(args) - 1) if args[k] == "-c"]
            force, remote, pairs = classify(rest)
            if force or any(re.search(r"mirror|\.push=\+", c) for c in configs):
                decide("deny", f"강제 push 는 하네스가 막는다. 필요하면 {OWNER}이 직접 실행한다.", data)
            if not pairs:
                pairs = [("HEAD", git_out(cwd, "rev-parse", "--abbrev-ref", "HEAD"))]
            url = git_out(cwd, "remote", "get-url", remote or "origin")
            if not url:
                continue
            check_rule(url, cwd, pairs, data, approved)


def check_rule(url, cwd, pairs, data, approved):
    full, _ = repo_ids(url)
    rule = find_rule(url)
    if not rule:
        return
    for _, dst in pairs:
        meaning = (rule.get("ask") or {}).get(dst)
        if meaning is not None:
            what = f"{meaning}({full} {dst})" if meaning else f"{full} {dst}"
            decide("ask", f"{what}으로 가는 push 다. {OWNER} 확인이 필요하다.", data, approved)
    if rule.get("harness"):
        base = rule.get("base") or "main"
        for src, dst in pairs:
            if dst != base or not src:
                continue
            files = changed_rule_files(cwd, src, base)
            if files is None:
                decide("ask", f"하네스 {base} 로 가는 push 인데 바뀐 규칙 파일을 잴 수 없다(origin/{base} 비교 실패). {OWNER} 확인이 필요하다.", data, approved)
            if files:
                decide("ask", f"하네스 {base} 로 가는 push 에 규칙 변경이 들어 있다: {' · '.join(files)}. 규칙 변경은 {OWNER} 확인을 거친다.", data, approved)


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        sys.exit(0)
    tin = data.get("tool_input") or {}
    command = tin.get("command") or tin.get("cmd") or ""
    if isinstance(command, list):
        command = " ".join(map(str, command))
    if not isinstance(command, str):
        sys.exit(0)
    approved = bool(re.search(r"(?:^|\s)" + re.escape(APPROVE) + r"=1(?:\s|$)", command))
    base_cwd = data.get("cwd") or os.getcwd()
    try:
        docs, consistent = read_heredocs(command, base_cwd)
        if not has_word(code_text(docs, command)):
            sys.exit(0)
        judge(command, base_cwd, data, approved, docs, consistent)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001  지키는 훅은 깨지면 닫힌다
        if not has_word(command):
            sys.exit(0)
        decide("ask", f"push 가드가 판정하지 못했다({type(exc).__name__}: {exc}). 열어 두지 않고 묻는다.", data, approved)
    sys.exit(0)


if __name__ == "__main__":
    main()
