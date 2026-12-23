"""Read Git objects as data. Never check out a revision or stage local edits."""

import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from difflib import unified_diff
from pathlib import Path, PurePosixPath

MAX_BYTES = 1_048_576
GENERATED = re.compile(
    r"(^|/)(node_modules|vendor|dist|build|__snapshots__|generated|\.next)/"
    r"|(^|/)(package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|go\.sum|"
    r".+\.lock|.+\.lockb|.+\.lock\.json|.+\.snap|.+\.min\.(js|css)|"
    r".+\.(generated|gen|g|pb)\.\w+|.+\.map)$", re.I)
GENERATED_HEADER = re.compile(
    r"(?im)^\s*(?://|#|/\*|\*|<!--)\s*(?:@generated\b|auto[- ]generated\b|code generated .*do not edit\b)")
SENSITIVE = re.compile(
    r"(^|/)(\.env(\..*)?|\.npmrc|\.pypirc|\.netrc|id_(rsa|ed25519)|"
    r".*\.(key|pem|pfx|p12|jks|tfvars(?:\.json)?)|(?:credentials|secrets?)(?:\.(json|ya?ml|toml))?)$", re.I)
# Exclude the entire source on high-confidence matches, including adjacent test or caller excerpts.
CREDENTIAL = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    rb"|\b(?:gh[pousr]_|github_pat_|sk-|xai-|AIza|[sr]k_live_|xox[baprs]-)[A-Za-z0-9_-]{20,}"
    rb"|\b[a-zA-Z][a-zA-Z0-9+.-]{1,20}://[^\s/:@]+:[^\s/@]+@"
    rb"|(?im:^[ \t]*(?:password|api[_-]?key|access[_-]?token|client[_-]?secret)[ \t]*[:=][ \t]*[\w+./=-]{20,}[ \t]*(?:#[^\r\n]*)?\r?$)"
    rb"""|(?i:\b(?:password|api[_-]?key|access[_-]?token|client[_-]?secret)\b["']?\s*[:=]\s*["'][^\s"']{16,}["'])""")
TEST = re.compile(r"(^|/)(__tests__|tests?|specs?|e2e)(/|$)|(^|/)test_|[._-](test|spec)s?\.|Test(s)?\.")
CI = re.compile(r"^([.]github/workflows/|[.]circleci/|[.]gitlab-ci|Jenkinsfile|azure-pipelines)")
DOC = re.compile(r"\.(mdx?|rst|txt|adoc)$|(^|/)(LICENSE|NOTICE|AUTHORS)$", re.I)
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def decode(data):
    return data.decode("utf-8", "replace")


def hunks(patch):
    """Yield contiguous edit runs, with one-based starts on each side."""
    old = new = None
    deleted = added = 0
    for line in patch.split("\n"):
        if line.startswith("\\"):  # Git's missing-final-newline marker
            continue
        match = HUNK.match(line)
        if (added or deleted) and (match or not line.startswith(("+", "-"))):
            yield old - deleted, deleted, new - added, added
            deleted = added = 0
        if line.startswith("diff --git "):
            old = new = None
        elif match:
            old, new = map(int, match.groups())
        elif old is not None:
            if line.startswith("-"):
                old += 1
                deleted += 1
            elif line.startswith("+"):
                new += 1
                added += 1
            elif line.startswith(" "):
                old += 1
                new += 1
    if added or deleted:
        yield old - deleted, deleted, new - added, added


@dataclass
class Change:
    path: str
    old_path: str
    status: str
    patch: str
    before: str = ""
    after: str = ""
    excluded: str = ""
    runs: list = field(default_factory=list)
    unmeasured_base: str = ""

    def __post_init__(self):
        if SENSITIVE.search(self.path) or SENSITIVE.search(self.old_path):
            self.excluded = "sensitive path"
        elif GENERATED.search(self.path):
            self.excluded = "generated, vendored, snapshot or lockfile"
        elif "Binary files " in self.patch and not re.search(r"^@@ ", self.patch, re.M):
            self.excluded = "binary"
        self.runs = list(hunks(self.patch))

    def attach(self, side, source):
        if side == "base":
            self.before = source
        else:
            if self.excluded or GENERATED.search(self.old_path):
                # Never send a patch containing the excluded base. Treat the readable head as all new.
                self.unmeasured_base = self.excluded or "generated or vendored path"
                self.excluded = ""
                self.before, self.patch, self.runs = "", "", []
            self.after = source
            if not self.patch and self.status == "M":
                # Git reports a staged deletion and an untracked replacement separately.
                lines = unified_diff(self.before.splitlines(True), source.splitlines(True), lineterm="")
                self.patch = "\n".join(line.removesuffix("\n") for line in lines)
                self.runs = list(hunks(self.patch))
            elif not self.patch and source:
                self.runs = [(0, 0, 1, line_count(source))]
                self.patch = "\n".join("+" + s for s in source.splitlines())

    @property
    def added(self):
        return sum(run[3] for run in self.runs)

    @property
    def deleted(self):
        return sum(run[1] for run in self.runs)

    @property
    def paired(self):
        return sum(min(run[1], run[3]) for run in self.runs)

    def edits(self, side):
        # Side 0 is the base, side 2 is the head.
        lines = (self.before if side == 0 else self.after).split("\n")
        for run in self.runs:
            start, count = run[side:side + 2]
            for i in range(start, min(start + count, len(lines) + 1)):
                yield i, lines[i - 1]


@dataclass(frozen=True)
class Blob:
    oid: str
    size: int
    regular: bool


def tracked_changes(data):
    """Pair NUL-delimited Git paths with patches, preserving renames and type changes."""
    if not data:
        return
    raw, patches = data.split(b"\0\0", 1)
    fields = iter(raw.split(b"\0"))
    parts = iter(re.split(rb"(?m)^diff --git ", patches)[1:])
    for header in fields:
        code = header.split()[-1]
        status = chr(code[0])
        old = os.fsdecode(next(fields))
        path = os.fsdecode(next(fields)) if status == "R" else old
        if status not in ("A", "D", "M", "R", "T"):
            raise ValueError("Resolve unmerged files before assessing risk.")
        patch = decode(next(parts))
        if status == "T":  # Git emits a deletion and an addition for a type change.
            patch += "diff --git " + decode(next(parts))
        yield Change(path, old, status, patch)
    if next(parts, None) is not None:
        raise ValueError("Unexpected patch structure. Cannot reliably pair paths with edits.")


def readable(path, change, side):
    if GENERATED.search(path) or SENSITIVE.search(path):
        return False
    if not change or not change.excluded:
        return True
    return side == "head" and change.status != "A" and change.excluded in (
        "symlink or submodule", "binary", "oversized", "generated source header")


class Repo:
    def __init__(self, path, base, head):
        self.path = Path(path).resolve()
        # Do not expose provider keys to Git helpers. Ignore inherited index overrides.
        self.env = {k: os.environ[k] for k in ("PATH", "HOME", "SYSTEMROOT") if k in os.environ}
        self.env.update(LC_ALL="C", GIT_LITERAL_PATHSPECS="1", GIT_OPTIONAL_LOCKS="0",
                        GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
        self.path = Path(os.fsdecode(self.git("rev-parse", "--show-toplevel").rstrip(b"\n")))
        self.head = self.resolve(head or "HEAD")
        self.local = head is None
        base_id = self.resolve(base) if base else self.default_base()
        self.base = decode(self.git("merge-base", base_id, self.head)).strip()
        self.shallow = self.git("rev-parse", "--is-shallow-repository").strip() == b"true"
        self.now = int(time.time()) if self.local else int(self.git("show", "-s", "--format=%ct", self.head))
        self.tree = self.read_tree(self.base)
        self.new = dict(self.tree) if self.local else self.read_tree(self.head)
        self.changes = self.diff()

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.path, env=self.env,
                                capture_output=True, check=False)
        if result.returncode:
            detail = decode(result.stderr).strip()[:300]
            raise ValueError(f"git {args[0]} failed. {detail} Check refs and fetch full history.")
        return result.stdout

    def resolve(self, ref):
        return decode(self.git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}")).strip()

    def default_base(self):
        for ref in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/heads/main",
                    "refs/remotes/origin/master", "refs/heads/master"):
            try:
                return self.resolve(ref)
            except ValueError:
                continue
        raise ValueError("Cannot infer the default branch. Specify --base REF or --base HEAD for local edits.")

    def read_tree(self, ref):
        tree = {}
        for row in self.git("ls-tree", "-rlz", ref).split(b"\0"):
            if row:
                header, path = row.split(b"\t", 1)
                mode, _, oid, size = header.split()
                tree[os.fsdecode(path)] = Blob(decode(oid), int(size) if size != b"-" else 0,
                                               mode.startswith(b"100"))
        return tree

    def local_blob(self, path):
        target = self.path / path
        if target.is_symlink() or target.resolve() != target or not target.is_file():
            return Blob("", 0, False)
        return Blob("", target.stat().st_size, True)

    def diff(self):
        args = [self.base] if self.local else [self.base, self.head]
        data = self.git("-c", f"core.bigFileThreshold={MAX_BYTES}", "diff",
                        "--raw", "-z", "-M", "--no-abbrev", "--patch", "--unified=3",
                        "--no-color", "--no-ext-diff", "--no-textconv", "--submodule=short", "--ignore-submodules=dirty",
                        *args, "--")
        changes = {}
        for change in tracked_changes(data):
            path, old = change.path, change.old_path
            changes[path] = change
            if self.local and change.status in ("R", "D"):
                self.new.pop(old, None)
            if self.local and change.status != "D":
                self.new[path] = self.local_blob(path)
            if change.excluded == "binary" and any(
                    b and b.size > MAX_BYTES for b in (self.tree.get(old), self.new.get(path))):
                change.excluded = "oversized"
        if self.local:
            for raw in self.git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
                if not raw:
                    continue
                path = os.fsdecode(raw)
                self.new[path] = self.local_blob(path)
                status = "M" if path in changes and changes[path].status == "D" else "A"
                changes[path] = Change(path, path, status, "")
        return changes

    def read_source(self, proc, path, blob):
        if not blob.regular:
            return None, "symlink or submodule"
        if blob.size > MAX_BYTES:
            return None, "oversized"
        if blob.oid:
            proc.stdin.write(blob.oid.encode() + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) != 3 or header[1] != b"blob" or int(header[2]) != blob.size:
                raise ValueError("Missing Git blob. Fetch a complete checkout.")
            data = proc.stdout.read(blob.size)
            proc.stdout.read(1)
        else:
            data = (self.path / path).read_bytes()
        if b"\0" in data[:8192]:
            return None, "binary"
        if CREDENTIAL.search(data):
            return None, "possible embedded credential"
        source = decode(data)
        if GENERATED_HEADER.search(source[:1024]):
            return None, "generated source header"
        return source, ""

    def sources(self, related=None):
        """Stream the base once, then changed head blobs. Fetch named dependencies only on demand."""
        old = {c.old_path: c for c in self.changes.values() if c.status != "A"}
        if related is None:
            batches = [("base", self.tree), ("head", self.changes)]
        else:
            batches = [("head", related)]
        with subprocess.Popen(["git", "cat-file", "--batch"], cwd=self.path, env=self.env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            for side, paths in batches:
                tree = self.tree if side == "base" else self.new
                for path in paths:
                    change = (old if side == "base" else self.changes).get(path)
                    if path not in tree or not readable(path, change, side):
                        continue
                    source, reason = self.read_source(proc, path, tree[path])
                    if change:
                        if source is not None:
                            change.attach(side, source)
                        else:
                            change.excluded = reason
                    if source is not None:
                        yield side, path, source, change
            proc.stdin.close()

    def churn(self, days):
        touched = {c.old_path for c in self.changes.values() if c.status != "A"}
        history = {path: [] for path in touched}
        if touched:
            since = self.now - days * 86400
            # The 'a' prefix keeps a blank email distinct from the double-NUL record separator.
            log = self.git("log", "--no-merges", "--no-renames", "--format=%x00%ct%x00a%ae",
                           "--name-only", "-z", f"--since=@{since}", self.base, "--",
                           *(sorted(touched) if sum(len(p) for p in touched) < 60000 else []))
            for path, stamp, author in history_entries(log):
                if path in history:
                    history[path].append((stamp, author))
        result = {}
        for path, change in self.changes.items():
            past = history.get(change.old_path, []) if change.status != "A" else []
            age = max(0, self.now - max(t for t, _ in past)) / 86400 if past else None
            result[path] = dict(commits=len(past), authors=len({a for _, a in past}),
                                age_days=round(age, 2) if past else None)
        return result


def history_entries(log):
    for block in log.lstrip(b"\0").split(b"\0\0"):
        fields = block.split(b"\0", 2)
        if len(fields) < 3:  # An empty commit can occur when scanning without a path filter.
            continue
        stamp, author, names = fields
        for name in names.removeprefix(b"\n").split(b"\0"):
            if name:
                yield os.fsdecode(name), int(stamp), author


def line_count(source):
    return source.count("\n") + int(bool(source) and not source.endswith("\n"))


def directory(path):
    return str(PurePosixPath(path).parent)
