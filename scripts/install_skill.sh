#!/bin/sh
set -eu

root=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
src="$root/skills/open-wealth-os"
dry_run=0
targets=""

usage() {
    cat <<'EOF'
用法: scripts/install_skill.sh [--dry-run] [--target DIR ...]

将 Open WealthOS Agent Skill 挂载到常见 AI Agent 技能目录：
  - $HOME/.agents/skills/open-wealth-os        (通用标准 / Codex / T3 Code)
  - $HOME/.claude/skills/open-wealth-os        (若已安装 Claude Code)
  - $HOME/.gemini/config/skills/open-wealth-os (若已安装 Antigravity / Gemini)
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) dry_run=1 ;;
        --target)
            shift
            [ $# -gt 0 ] || { echo "缺少 --target 目录参数" >&2; exit 2; }
            targets="${targets}${targets:+
}$1"
            ;;
        -h|--help) usage; exit 0 ;;
        *) echo "未知参数: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

[ -f "$src/SKILL.md" ] || { echo "未找到 Skill 源文件: $src/SKILL.md" >&2; exit 1; }

if [ -z "$targets" ]; then
    targets="$HOME/.agents/skills"
    [ -d "$HOME/.claude" ] && targets="${targets}
$HOME/.claude/skills"
    [ -d "$HOME/.gemini/config" ] && targets="${targets}
$HOME/.gemini/config/skills"
    [ -d "$HOME/.codex" ] && targets="${targets}
$HOME/.codex/skills"
fi

printf '%s\n' "$targets" | while IFS= read -r dir; do
    [ -n "$dir" ] || continue
    dest="$dir/open-wealth-os"
    if [ "$dry_run" -eq 1 ]; then
        printf '[dry-run] ln -s %s -> %s\n' "$src" "$dest"
        continue
    fi
    mkdir -p "$dir"
    if [ -L "$dest" ]; then
        rm "$dest"
    elif [ -e "$dest" ]; then
        printf '跳过已存在的非软链接目录: %s\n' "$dest" >&2
        continue
    fi
    ln -s "$src" "$dest"
    printf '已挂载 Open WealthOS Skill: %s\n' "$dest"
done
