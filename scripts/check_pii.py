#!/usr/bin/env python3
"""Release gate. Match normalized forbidden terms by digest without storing cleartext."""
import hashlib
from pathlib import Path
import re
import sys
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
BLOCKED = {
    2: {
        "53c9dd5e587c6493698d7ad3e6c3e86861849fabe80c1294f2c3a6ab09c68394",
        "acd6453c01065dd0bd2547000ef0c56dc4384f9b24ccd84dde1a3fd0917ce8de",
    },
    3: {
        "03ab3621215ea873e4191516388e3709b1da0379dc40cf080c2752c46ab68239",
        "475b70b8310a8ccd22d2edfd2eb1274a3835c6fc2ef52480ec2c738b7c5a5327",
        "4e4e63e317f5de6b5a50c4d9671a4bb3504053af525acea0fd26e7b92c28269e",
        "5122c7c043b056bf6ab1771c328d3d7e3f9ad48a80f009484eeb443cf41e42c4",
        "614b66ed2bbce16f9a03be9c97630819112315f5ec7f1c37bc0b4305be0f2b14",
        "dbfec99b153da365906c7712b9246c38ae1caf0497faf2ae5935229b51583d46",
    },
    4: {
        "702c213feab1671de4c5ec5ad0b37d767550adaa57da03882226a03a40bb7211",
    },
    5: {
        "a88d20d855fe3419a758c16607f452f82a93d50a7eb6f50b7a1e77f6af40e63d",
    },
    7: {
        "3677d080a21d5ef4f8d78c3380a3043e7024621047843499bb6e56b9970b565e",
        "9dbe542a666616d455ae50c0630ee221df04835faea79c106be82a725368e565",
    },
    9: {
        "5388bc10736a0eff09be2ab9c8369a9c1cd14ef7916dafe4e177da6903aefdec",
    },
}
PATTERNS = {
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "home": re.compile(r"(?:/(?:users|home)/[^/\s]+|[a-z]:[\\/]users[\\/][^\\/\s]+)", re.I),
    "private data": re.compile(r"\b(?:\d{17}[0-9x]|1[3-9]\d{9})\b", re.I),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", re.I),
}


def matches(raw):
    text = unicodedata.normalize("NFKC", raw).casefold()
    for label, pattern in PATTERNS.items():
        if pattern.search(text):
            yield label
    for run in re.findall(r"[a-z]+|[\u3400-\u9fff]+|[0-9]+", text):
        for size, digests in BLOCKED.items():
            for i in range(len(run) - size + 1):
                if hashlib.sha256(run[i:i + size].encode()).hexdigest() in digests:
                    yield "blocked term"
                    return


def public_install_line(rel, line):
    # The public repository owner is part of the literal clone URL. Match only
    # that exact command in the installation guides. Never exempt a username.
    if rel.as_posix() not in {"README.md", "skills/open-wealth-os/references/connect-cards.md"}:
        return False
    match = re.fullmatch(r"(?:> +)?git clone (https://github\.com/[^/\s]+/open-wealth-os\.git) ~/.local/share/open-wealth-os", line)
    return bool(match and hashlib.sha256(match[1].encode()).hexdigest() ==
                "7debe2e2fd367c46e55b6fb17e299cd718d2241fbe7389dbbb5a05ce1a7b82ec")


def scan(root):
    scanned = 0
    hits = 0
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if ".git" in rel.parts or "__pycache__" in rel.parts:
            continue
        if path.is_symlink():
            print("FAIL symlink")
            hits += 1
            continue
        if not path.is_file():
            continue
        scanned += 1
        safe_name = not any(matches(str(rel)))
        if not safe_name:
            print("FAIL filename")
            hits += 1
        try:
            content = path.read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, OSError):
            print("FAIL unreadable", rel if safe_name else "[redacted]")
            hits += 1
            continue
        for line, raw in enumerate(content.splitlines(), 1):
            if public_install_line(rel, raw):
                continue
            for label in matches(raw):
                print("FAIL", rel if safe_name else "[redacted]", line, label)
                hits += 1
    print(f"PII gate: files={scanned}, hits={hits}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(scan(ROOT))
