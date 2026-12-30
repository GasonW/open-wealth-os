"""Local Markdown analysis archive with a compact, workspace-relative index."""
from datetime import datetime
import json
import re
from uuid import uuid4

from .storage import RESEARCH, FinanceError, atomic_write

CATEGORIES = ("诊断", "复盘", "决策", "研究")


def folder(store):
    return store.vault / RESEARCH if store.mirror_vault or store.settings.get("obsidian_root") else store.root / "notes"


def _index(root):
    index = root / ".analysis-index.json"
    if not index.exists():
        return []
    rows = json.loads(index.read_text(encoding="utf-8"))
    keys = ("file", "title", "category", "summary", "created")
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and all(isinstance(row.get(k), str) for k in keys)
        and re.fullmatch(r"analysis-[a-f0-9]{32}\.md", row["file"]) for row in rows
    ):
        raise FinanceError("专题分析索引格式无效")
    return rows


def entries(store, *, limit=None, content=False):
    root = folder(store)
    rows = []
    for row in _index(root):
        name = row["file"]
        path = root / name
        if path.is_symlink() or not path.is_file():
            continue
        if content:
            row["body"] = path.read_text(encoding="utf-8").partition("\n\n")[2]
        rows.append(row)
        if limit and len(rows) >= limit:
            break
    return rows


def save(store, title, category, summary, body):
    title, summary = title.strip(), summary.strip()
    if not title or not (summary or body.strip()):
        raise FinanceError("请提供分析标题和结论或正文")
    root = folder(store)
    name = f"analysis-{uuid4().hex}.md"
    item = dict(title=title, category=category, summary=summary, file=name,
                created=datetime.now().isoformat(timespec="seconds"))
    index = [item, *_index(root)]
    header = f'# {title}\n{item["created"][:10]} · {category}'
    if summary:
        header += "\n" + summary
    text = f'{header}\n\n{body.strip()}\n'
    atomic_write(root / name, text)
    atomic_write(root / ".analysis-index.json", json.dumps(index, ensure_ascii=False, indent=2) + "\n")
    return item | {"路径": str(root / name)}
