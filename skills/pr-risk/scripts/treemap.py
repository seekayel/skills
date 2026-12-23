"""A standalone, script-free SVG. Paired edits count once, in yellow."""

import re
from collections import Counter
from xml.sax.saxutils import escape

COLORS = ("#14a36c", "#e05655", "#f4c342")
INK, MUTED, PAPER = "#132a40", "#496178", "#f7fafc"


def clean(text):
    return escape(re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff\ufffe\uffff]", "�", text))


def counts(row):
    both = row["modified"]
    return row["added"] - both, row["deleted"] - both, both


def bands(runs):
    """Locate edit bands on an axis that retains removed lines and pairs replacements."""
    inserted = 0
    for start, old, _, new in runs:
        position = max(0, start - 1) + inserted
        paired = min(old, new)
        if paired:
            yield position, paired, COLORS[2]
        if new != old:
            yield position + paired, abs(new - old), COLORS[0] if new > old else COLORS[1]
        inserted += new - paired


def partition(items, x, y, w, h):
    """Bisect by weight along the longer edge, retaining each directory's bounds."""
    if len(items) == 1:
        yield items[0][0], x, y, w, h
        return
    total = sum(v for _, v in items)
    taken = 0
    for i in range(1, len(items)):
        taken += items[i - 1][1]
        if taken * 2 >= total:
            break
    ratio = taken / total
    if w >= h:
        yield from partition(items[:i], x, y, w * ratio, h)
        yield from partition(items[i:], x + w * ratio, y, w * (1 - ratio), h)
    else:
        yield from partition(items[:i], x, y, w, h * ratio)
        yield from partition(items[i:], x, y + h * ratio, w, h * (1 - ratio))


def render(repo, metrics, weights, grade):
    changes = {row["path"]: row for row in metrics["files"]}
    paths = set(repo.new) | set(changes)  # includes deletions, avoids duplicate boxes for renames
    sizes, groups = Counter(), {}
    for path in sorted(paths):
        blob = repo.new.get(path) or repo.tree.get(path)
        row = changes.get(path, {})
        size = max(1, weights.get(path, (blob.size // 60) if blob else 0),
                   row["prior_lines"] + counts(row)[0] if row else 0, sum(counts(row)) if row else 0)
        node = groups
        prefix = ""
        for part in path.split("/")[:-1]:
            prefix += part + "/"
            sizes[prefix] += size
            node = node.setdefault(prefix, {})
        node[path] = None
        sizes[path] = size

    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="800" viewBox="0 0 900 600" '
           'role="img" aria-labelledby="title desc">',
           '<title id="title">Repository change map</title>',
           '<desc id="desc">Files grouped by directory. Green additions, red removals, yellow replacements.</desc>',
           '<style>text{font-family:ui-sans-serif,system-ui,sans-serif} .file:hover rect:first-of-type{stroke:#153854;stroke-width:2}</style>']

    def rect(x, y, w, h, color, radius=0):
        svg.append(f'<rect x="{x:.3f}" y="{y:.3f}" width="{w:.3f}" height="{h:.3f}" '
                   f'rx="{radius}" fill="{color}"/>')

    def label(x, y, text, size=13, color=INK, weight=500, width=900):
        limit = int(width / (.59 * size))
        if limit < 4:
            return
        if len(text) > limit:
            text = text[:limit // 2 - 1] + "…" + text[-limit // 2 + 1:]
        svg.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" '
                   f'font-weight="{weight}" fill="{color}">{clean(text)}</text>')

    def draw(node, x, y, w, h):
        entries = sorted(((k, sizes[k]) for k in node), key=lambda p: -p[1])
        for path, left, top, width, height in partition(entries, x, y, w, h):
            pad = min(1.5, min(width, height) * .03)
            left, top, width, height = left + pad, top + pad, width - 2 * pad, height - 2 * pad
            if node[path] is not None:
                header = 23 if width > 105 and height > 82 else 0
                if header:
                    rect(left, top, width, height, "#d7e1ea", 3)
                    label(left + 7, top + 16, path, 12, MUTED, 650, width - 14)
                draw(node[path], left, top + header, width, height - header)
                continue
            draw_file(path, left, top, width, height)

    def draw_file(path, left, top, width, height):
        row = changes.get(path)
        edits = counts(row) if row else (0, 0, 0)
        caption = f"+{edits[0]}  −{edits[1]}  ~{edits[2]}"
        title = f"{path} · {caption}" if row else path
        svg.append(f'<g class="file"><title>{clean(title)}</title>')
        rect(left, top, width, height, "#c1d0dd" if row else "#e7edf3", 2)
        if row and sum(edits):
            scale = height / sizes[path]
            for start, length, color in bands(repo.changes[path].runs):
                band = min(height, max(1.5, length * scale))
                y = min(start * scale, height - band)
                rect(left, top + y, width, band, color)
        if width > 52 and height > 23:
            name = path.split("/")[-1]
            show_counts = row and height > 55 and width > 128
            if row:
                extent = max(len(name) * 8 + 12, len(caption) * 7 + 12 if show_counts else 0)
                rect(left + 3, top + 3, min(width - 6, extent), 37 if show_counts else 18, PAPER, 2)
            label(left + 7, top + 16, name, 12, INK if row else MUTED, 650 if row else 400, width - 14)
            if show_counts:
                label(left + 7, top + 33, caption, 11, MUTED, 550, width - 14)
        svg.append("</g>")

    rect(0, 0, 900, 600, PAPER)
    label(22, 33, "Repository changes", 22, INK, 730)
    label(22, 55, f"{len(changes):,} touched  /  {len(paths):,} files     ·     {grade.upper()} RISK", 13, MUTED, 600)
    totals = [sum(values) for values in zip(*(counts(c) for c in changes.values()))] or [0] * 3
    for i, (total, color, word) in enumerate(zip(totals, COLORS, ("added", "removed", "modified"))):
        x = 421 + 156 * i
        rect(x, 31, 13, 13, color, 3)
        label(x + 20, 43, f"{total:,} {word}", 13, INK, 600)
    if groups:
        draw(groups, 19, 72, 862, 481)
    label(22, 580, "Area reflects file size. Bands follow line order. Hover for paths and counts.", 13, MUTED)
    return "\n".join(svg + ["</svg>"])
