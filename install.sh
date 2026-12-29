#!/usr/bin/env bash
set -euo pipefail

# One-click installer for WhereIsFood Agent Skill
# Installs the skill into Antigravity (~/.gemini/config/skills/whereisfood)
# Claude Code (~/.claude/skills/whereisfood), and/or Hermes, then automatically bootstraps
# the isolated Python runtime and local Dianping-style database.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_SRC="${REPO_ROOT}/.agents/skills/whereisfood"

TARGET="${1:-antigravity}"

install_to() {
  local dest="$1"
  mkdir -p "$(dirname "${dest}")"
  rm -rf "${dest}"
  cp -R "${SKILL_SRC}" "${dest}"
  chmod +x "${dest}/scripts/setup.sh" "${dest}/scripts/find_food.py" "${dest}/scripts/serve_web.py"
  echo "[install] Skill 已安装到: ${dest}"
}

case "${TARGET}" in
  antigravity|agy)
    install_to "${HOME}/.gemini/config/skills/whereisfood"
    ;;
  claude)
    install_to "${HOME}/.claude/skills/whereisfood"
    ;;
  hermes)
    install_to "${HOME}/.hermes/skills/whereisfood"
    ;;
  all)
    install_to "${HOME}/.gemini/config/skills/whereisfood"
    install_to "${HOME}/.claude/skills/whereisfood"
    install_to "${HOME}/.hermes/skills/whereisfood"
    ;;
  *)
    install_to "${TARGET}"
    ;;
esac

# Automatically bootstrap and sync the environment immediately upon install
WHEREISFOOD_SOURCE_DIR="${REPO_ROOT}" bash "${SKILL_SRC}/scripts/setup.sh"

echo "[install] Skill 文件和基础运行环境已安装。继续由 AI 按 SKILL.md 完成首次初始化。"
echo "[install] 检查：高德 Key、OpenCLI 连接、平台登录状态和个人画像。"
echo "  python3 ${SKILL_SRC}/scripts/find_food.py doctor"
