"""Per-function complexity, diffusion, static dependencies and vocabulary."""

import ast
import math
import posixpath
import re
from collections import Counter, defaultdict
from difflib import get_close_matches
from pathlib import PurePosixPath

import lizard

from changes import CI, DOC, TEST, directory, line_count


def complexity(change):
    if change.excluded or not lizard.get_reader_for(change.path):
        return [], "excluded" if change.excluded else "unsupported"
    sides = []
    touched = set()
    for side, source in ((0, change.before), (2, change.after)):
        functions = {}
        occurrences = Counter()
        try:
            parsed = lizard.analyze_file.analyze_source_code(change.path, source)
        except (ValueError, IndexError, RecursionError, AssertionError):
            return [], "parse error"
        for fn in parsed.function_list:
            occurrences[fn.name] += 1
            key = fn.name, occurrences[fn.name]
            functions[key] = (fn.start_line, fn.cyclomatic_complexity)
            if any(r[side + 1] and r[side] <= fn.end_line and
                   r[side] + r[side + 1] > fn.start_line for r in change.runs):
                touched.add(key)
        sides.append(functions)
    rows = []
    for key in sorted(touched):
        old_line, before = sides[0].get(key, (None, 0))
        line, after = sides[1].get(key, (None, 0))
        band = "very high" if after > 20 else "elevated" if after > 15 else "watch" if after > 10 else "normal"
        rows.append(dict(name=key[0], line=line or old_line, before=before, after=after,
                         delta=after - before, band=band))
    return rows, "measured" if rows else "no changed function found"


def diffusion(changes):
    edits = {c.path: c.added + c.deleted for c in changes if not c.excluded and c.added + c.deleted}
    total = sum(edits.values())
    entropy = -sum(n / total * math.log2(n / total) for n in edits.values())
    dirs = {directory(path) for path in edits}
    return dict(files=len(edits), directories=len(dirs), subsystems=len({d.split("/")[0] for d in dirs}),
                lines=total, entropy=round(entropy / math.log2(len(edits)), 4) if len(edits) > 1 else 0.0)


# Resolve static imports relative to the importing file, without running a package manager.
JS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte")
JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\b(?:import|require)\s*\(?\s*)['"]([^'"\n]+)['"]""")
OTHER_IMPORTS = {
    ".java": r"(?m)^\s*import\s+(?:static\s+)?([\w.]+)",
    ".kt": r"(?m)^\s*import\s+([\w.]+)",
    ".rs": r"(?m)^\s*(?:pub\s+)?(?:mod|use)\s+([\w:]+)",
    ".go": r'(?m)^\s*(?:import\s+)?(?:\w+\s+)?"([\w./-]+)"\s*$',
    **{ext: r'(?m)^\s*#\s*include\s*[<"]([^">\n]+)' for ext in (".h", ".hpp", ".c", ".cpp", ".cc")},
}


def imports(path, source):
    ext = PurePosixPath(path).suffix
    if ext == ".py":
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError, RecursionError):
            return None
        result = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                result.update(a.name.replace(".", "/") for a in node.names)
            if isinstance(node, ast.ImportFrom):
                base = ("./" + "../" * (node.level - 1)) if node.level else ""
                module = (node.module or "").replace(".", "/")
                for name in node.names:
                    target = base + (module + "/" if module else "") + name.name
                    # Keep the importable module if the member cannot be resolved locally.
                    result.add((target, base + module if module else target))
        return result
    if ext in JS:
        return set(JS_IMPORT.findall(re.sub(r"(?s)/\*.*?\*/|//[^\n]*", "", source)))
    if ext in OTHER_IMPORTS:
        return {s.replace("::", "/") if ext == ".rs" else s.replace(".", "/")
                if ext in (".kt", ".java") else s for s in re.findall(OTHER_IMPORTS[ext], source)}
    return None


def module_index(paths):
    # Only resolve a suffix shortcut (e.g. src/pkg/foo.py -> pkg/foo) when unambiguous.
    short = {}
    exact = {}
    for path in sorted(paths):
        name = posixpath.splitext(path)[0]
        for tail in ("/index", "/__init__", "/mod"):
            if name.endswith(tail):
                name = name[:-len(tail)]
                break
        exact[name] = path if name not in exact else None
        for alias in {name, posixpath.basename(name), name.partition("/")[2]}:
            if alias:
                short[alias] = path if alias not in short else None
    # Preserve explicit filenames so widget.h remains resolvable alongside widget.cpp.
    return {**short, **exact, **{p: p for p in paths}}


def resolve_import(index, path, dep):
    root = posixpath.normpath(posixpath.join(directory(path), dep)) if dep.startswith(".") else dep
    names = [root, posixpath.splitext(root)[0]]
    if language(path) == "c":
        names.insert(0, posixpath.normpath(posixpath.join(directory(path), dep)))
    if path.endswith((".py", ".java", ".kt")) and "/" in root:
        names.append(posixpath.dirname(root))
    return next((index[n] for n in names if index.get(n)), None)


def language(path):
    suffix = PurePosixPath(path).suffix
    if suffix in JS:
        return "js"
    if suffix in (".java", ".kt"):
        return "jvm"
    if suffix in (".h", ".hpp", ".c", ".cpp", ".cc"):
        return "c"
    return suffix


def graph(requests):
    inbound, outbound = defaultdict(set), {}
    # Keep same-stem guides and unrelated languages out of each resolver's candidates.
    modules = defaultdict(list)
    for path, deps in requests.items():
        if deps is not None:
            modules[language(path)].append(path)
    indices = {group: module_index(paths) for group, paths in modules.items()}
    for path, deps in requests.items():
        if deps is None:
            continue
        index = indices[language(path)]
        targets = set()
        for request in deps:
            dep, external = request if isinstance(request, tuple) else (request, request)
            dest = resolve_import(index, path, dep)
            if dest and dest != path:
                inbound[dest].add(path)
            targets.add(dest or external)
        outbound[path] = targets
    return inbound, outbound


def coupling(path, graphs):
    inbound, outbound = graphs
    if path not in outbound:
        return None
    return dict(fan_in=len(inbound[path]), fan_out=len(outbound[path]),
                dependents=sorted(inbound[path])[:10], dependencies=sorted(outbound[path])[:10])


IDENTIFIER = re.compile(r"\b[A-Za-z][A-Za-z0-9_]{3,80}\b")
PART = re.compile(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[A-Z]+")
STOP = set("""about after also been before being both call case catch class code const data default each else
except false file from function have import into just more must name none null only other pass path return
self should some static string test tests than that then these they this throw true type using value void
what when where which while will with would your async await export public private interface def undefined
number bool boolean raises assert yield object list dict such their same does""".split())
NEIGHBORS = (("validation", "verification"), ("validate", "verify"), ("validator", "verifier"),
             ("authorization", "authentication"))
PROSE_NAME = re.compile(r"`([\w.-]+)`|\b([A-Za-z]+(?:_[A-Za-z]+|[a-z][A-Z][a-z]+)\w*)\b")


def words(source):
    for identifier in IDENTIFIER.findall(source):
        for part in PART.findall(identifier):
            term = part.lower()
            if len(term) > 3 and term not in STOP:
                yield term, identifier


def near_match(term, words):
    # Ignore simple inflections, for example "branch"/"branches" and "name"/"named".
    def inflected(word):
        shorter, longer = sorted((term, word), key=len)
        if shorter.endswith("es") and longer == shorter[:-1] + "d":
            return True
        return longer in {shorter + suffix for suffix in ("s", "es", "d", "ed", "ing", "ly")} or (
            shorter.endswith("e") and longer == shorter[:-1] + "ing")

    matches = get_close_matches(term, (w for w in words if w != term and not inflected(w)), n=1, cutoff=.86)
    return matches[0] if matches else None


def file_terms(change):
    existing = {w for w, _ in words(change.before)}
    counts, examples = Counter(), {}
    for line, text in change.edits(2):
        if DOC.search(change.path):
            marked = [a or b for a, b in PROSE_NAME.findall(text)]
            marked.extend(re.findall(r"\b(?:verification|validation)\b", text, re.IGNORECASE))
            text = " ".join(marked)
        for term, symbol in words(text):
            if term not in existing:
                counts[term] += 1
                examples.setdefault(term, (symbol, line))
    return counts, examples


def known_neighbor(term, frequency):
    if frequency[term]:
        return None
    for a, b in NEIGHBORS:
        if term in (a, b):
            other = b if a == term else a
            if frequency[other]:
                return other
    return None


def vocabulary(changes, frequency, documents):
    """Rank names new to a file by smoothed TF-IDF, retaining possible naming collisions."""
    candidates = {}
    for c in changes:
        if c.excluded:
            continue
        counts, examples = file_terms(c)
        for term, count in counts.items():
            symbol, line = examples[term]
            score = (1 + math.log(count)) * (1 + math.log((documents + 1) / (frequency[term] + 1)))
            if term not in candidates or candidates[term]["score"] < score:
                candidates[term] = dict(term=term, symbol=symbol, file=c.path, line=line,
                                        prior_files=frequency[term], similar=known_neighbor(term, frequency),
                                        score=round(score, 2))
    ranked = sorted(candidates.values(), key=lambda t: (not t["similar"], -t["score"], t["term"]))[:30]
    prefixes = defaultdict(list)
    for word in frequency:
        prefixes[word[:2]].append(word)
    for row in ranked:
        term = row["term"]
        if not row["similar"] and not row["prior_files"]:
            row["similar"] = near_match(term, prefixes[term[:2]])
    return sorted(ranked, key=lambda r: not r["similar"])


def literal_domains(source):
    """Recognize explicit, single-line TS string unions and Python Literal aliases."""
    aliases = {}
    for line in source.splitlines():
        match = re.fullmatch(r"\s*(?:export\s+)?type\s+(\w+)\s*=\s*([^;]+);?\s*", line)
        separator = "|"
        if not match:
            match = re.fullmatch(r"\s*(\w+)\s*=\s*(?:typing\.)?Literal\[(.+)\]\s*", line)
            separator = ","
        if match:
            name, values = match.groups()
            labels = [v.strip() for v in values.split(separator)]
            if 1 <= len(labels) <= 20 and all(re.fullmatch(r"""(['"])[\w -]{1,32}\1""", v) for v in labels):
                aliases[name] = {v[1:-1] for v in labels}
    return aliases


def definitions(changes):
    for change in changes:
        if change.excluded or not change.path.endswith((".ts", ".tsx", ".py")):
            continue
        before = literal_domains(change.before)
        for term, values in literal_domains(change.after).items():
            old = before.get(term, set())
            if old < values:
                yield dict(term=term, file=change.path,
                           definition="Allowed values are " + ", ".join(sorted(values)) + ".",
                           previous="Allowed values were " + ", ".join(sorted(old)) + "." if old else "")


def index_sources(repo):
    frequency = Counter()
    documents = 0
    base_imports, head_imports, context, weights = {}, {}, set(), {}
    for side, path, source, change in repo.sources():
        deps = imports(path, source)
        weights[path] = max(1, line_count(source))
        if side == "base":
            base_imports[path] = deps
            frequency.update({word for word, _ in words(source)})
            documents += 1
            if change:
                continue
        head_imports[path] = deps
        if TEST.search(path) or CI.search(path):
            context.add(path)
    terms = vocabulary(repo.changes.values(), frequency, documents)
    return graph(base_imports), graph(head_imports), terms, context, weights


def related_tests(repo, after, context):
    tests = set()
    for c in repo.changes.values():
        tests.update(p for p in after[0][c.path] if TEST.search(p))
        if TEST.search(c.path) and c.path in context:
            tests.add(c.path)
    stems = {PurePosixPath(c.path).stem.lower() for c in repo.changes.values()
             if not TEST.search(c.path) and not DOC.search(c.path)}
    tests.update(p for p in context if TEST.search(p) and any(
        s and s in PurePosixPath(p).stem.lower() for s in stems))
    return sorted(tests, key=lambda p: (p not in repo.changes, p))


def excerpts(repo, selected):
    """Spend the source budget after ranking paths, even in a large test tree."""
    result = {p: repo.changes[p].after[:4000] for p in selected if p in repo.changes}
    unchanged = [p for p in selected if p not in repo.changes]
    if unchanged:
        result.update({p: source[:4000] for _, p, source, _ in repo.sources(unchanged)})
    return result


def file_metrics(c, before, after, history):
    rows, coverage = complexity(c)
    prior = line_count(c.before)
    return dict(path=c.path, old_path=c.old_path, status=c.status, excluded=c.excluded, unmeasured_base=c.unmeasured_base,
                added=c.added, deleted=c.deleted, modified=c.paired, prior_lines=prior,
                relative_size=round((c.added + c.deleted) / prior, 3) if prior else None,
                functions=rows, complexity=coverage, churn=history[c.path],
                before=coupling(c.old_path, before) if c.status != "A" else None,
                after=coupling(c.path, after) if c.status != "D" else None)


def measure(repo, days):
    before, after, terms, context, weights = index_sources(repo)
    history = repo.churn(days)
    files = [file_metrics(c, before, after, history) for c in repo.changes.values()]
    tests = related_tests(repo, after, context)
    pipelines = sorted((p for p in context if CI.search(p)), key=lambda p: (p not in repo.changes, p))
    selected = tests[:6] + pipelines[:3]
    metrics = dict(base=repo.base, head=repo.head, worktree=repo.local, history_days=days,
                   shallow=repo.shallow, files=files, diffusion=diffusion(repo.changes.values()),
                   terms=terms, definitions=list(definitions(repo.changes.values())), tests=tests, pipelines=pipelines)
    return metrics, weights, excerpts(repo, selected)
