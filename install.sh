#!/usr/bin/env bash
set -euo pipefail

# One-click installer for WhereIsFood Agent Skill
# Installs the skill into Antigravity (~/.gemini/config/skills/whereisfood)
# and/or Claude Code (~/.claude/skills/whereisfood), then automatically bootstraps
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

echo "[install] 完成！你现在可以直接让 AI 助手推荐附近高分美食，或运行："
echo "  python3 ${SKILL_SRC}/scripts/find_food.py --location '上海静安寺' --mode walking"
