#!/usr/bin/env bash
set -euo pipefail

# WhereIsFood Skill Auto-Bootstrap & Environment Sync Script
# Automatically prepares an isolated Python runtime, installs/syncs the whereisfood package,
# and initializes the local Dianping-style SQLite database.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
RUNTIME_DIR="${WHEREISFOOD_HOME:-$HOME/.whereisfood}"
VENV_DIR="${RUNTIME_DIR}/venv"
STAMP_FILE="${RUNTIME_DIR}/.env_ready"
VERSION="0.1.1"

mkdir -p "${RUNTIME_DIR}"

DEFAULT_REPO_URL="https://github.com/jiaofengzi/whereisfood-public.git"
REPO_URL="${WHEREISFOOD_REPO_URL:-$DEFAULT_REPO_URL}"

# Locate whereisfood source directory (supports workspace install or standalone skill install)
SOURCE_DIR=""
if [[ -n "${WHEREISFOOD_SOURCE_DIR:-}" && -f "${WHEREISFOOD_SOURCE_DIR}/pyproject.toml" ]]; then
  SOURCE_DIR="${WHEREISFOOD_SOURCE_DIR}"
elif [[ -f "${SKILL_DIR}/../../../pyproject.toml" ]]; then
  SOURCE_DIR="$(cd "${SKILL_DIR}/../../.." && pwd)"
elif [[ -f "${RUNTIME_DIR}/src/pyproject.toml" ]]; then
  SOURCE_DIR="${RUNTIME_DIR}/src"
elif [[ -n "${REPO_URL}" ]]; then
  echo "[whereisfood] 正在从远程仓库同步源码: ${REPO_URL}" >&2
  git clone --depth 1 "${REPO_URL}" "${RUNTIME_DIR}/src" >&2
  SOURCE_DIR="${RUNTIME_DIR}/src"
fi

# 1. Create isolated virtual environment if missing
if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  echo "[whereisfood] 正在初始化独立运行环境 (${VENV_DIR})..." >&2
  if command -v uv >/dev/null 2>&1; then
    uv venv "${VENV_DIR}" --quiet
  else
    python3 -m venv "${VENV_DIR}"
  fi
fi

# 2. Install/sync whereisfood package into the venv
if [[ -n "${SOURCE_DIR}" ]]; then
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "${VENV_DIR}/bin/python" --no-build-isolation --no-deps -e "${SOURCE_DIR}" --quiet 2>/dev/null \
      || "${VENV_DIR}/bin/python" -m pip install --no-build-isolation --no-deps -e "${SOURCE_DIR}" -q 2>/dev/null \
      || true
  else
    "${VENV_DIR}/bin/python" -m pip install --no-build-isolation --no-deps -e "${SOURCE_DIR}" -q 2>/dev/null || true
  fi
  # Always write a .pth file so import works even in restricted offline environments without pip/setuptools
  SITE_PKG="$("${VENV_DIR}/bin/python" -c 'import site; print(site.getsitepackages()[0])')"
  echo "${SOURCE_DIR}" > "${SITE_PKG}/whereisfood_local.pth"
fi

# 3. Initialize / sync local Dianping-style SQLite database
"${VENV_DIR}/bin/python" -m whereisfood.cli sync >/dev/null

# 4. Ensure OpenCLI (optional real Dianping + Xiaohongshu 点点) is ready & patched
if ! command -v opencli >/dev/null 2>&1 && [[ ! -x "$HOME/.local/bin/opencli" ]]; then
  if command -v npm >/dev/null 2>&1; then
    echo "[whereisfood] 正在安装 @jackwener/opencli..." >&2
    npm install -g @jackwener/opencli >/dev/null 2>&1 || true
    NPM_PREFIX="$(npm prefix -g 2>/dev/null || true)"
    if [[ -n "${NPM_PREFIX}" && -x "${NPM_PREFIX}/bin/opencli" ]]; then
      mkdir -p "$HOME/.local/bin"
      ln -sf "${NPM_PREFIX}/bin/opencli" "$HOME/.local/bin/opencli"
    fi
  fi
fi
"${VENV_DIR}/bin/python" -m whereisfood.cli patch-opencli >/dev/null 2>&1 || true

# 5. Write readiness stamp
cat > "${STAMP_FILE}" <<EOF
version=${VERSION}
source_dir=${SOURCE_DIR}
synced_at=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
EOF

echo "[whereisfood] 环境与点评数据库已就绪 (${RUNTIME_DIR})" >&2
