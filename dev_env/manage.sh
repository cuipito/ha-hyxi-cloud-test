#!/bin/bash

# Get the directory where the script is located
SCRIPT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)" || exit 1
cd -- "$SCRIPT_DIR" || exit 1

ACTION="$1"

# Optional Home Assistant image channel for start/restart, used as the image tag
check_channel() {
  local channel="${1:-stable}"
  case "$channel" in
    stable | beta | dev) ;;
    *)
      echo "❌ ERROR: Unknown channel '$channel' (use stable, beta or dev)." >&2
      exit 1
      ;;
  esac
}

# Wipe the sandbox config, then copy the golden image in when there is one
fresh_config() {
  echo "🧹 Wiping old Sandbox..."
  rm -rf -- ha_testing_config
  mkdir -p -- ha_testing_config

  if [[ -d "ha_testing_seed" ]]; then
    echo "🌱 Seeding from Golden Image..."
    cp -Rp -- ha_testing_seed/. ha_testing_config/
  else
    echo "⚠️ No ha_testing_seed found! Starting a fresh instance (Onboarding required)."
  fi
}

# The exact hyxi-cloud-api version the integration's manifest.json requires
pinned_api_version() {
  python3 - ../custom_components <<'PY'
import json
import re
import sys
from pathlib import Path

(manifest,) = Path(sys.argv[1]).glob("*/manifest.json")
for requirement in json.loads(manifest.read_text())["requirements"]:
    match = re.fullmatch(r"hyxi-cloud-api==(\S+)", requirement)
    if match:
        print(match.group(1))
        break
else:
    sys.exit(f"❌ ERROR: no exact hyxi-cloud-api pin in {manifest}")
PY
}

case "$ACTION" in
  sync-git)
    echo "☁️  Fetching latest from GitHub..."
    git fetch --all

    echo "🏠 Updating local 'main'..."
    git checkout main
    git pull origin main

    echo "🛠️  Updating local 'dev'..."
    git checkout dev
    git pull origin dev

    echo "🔀 Merging 'main' into 'dev'..."
    if git merge main -m "chore: sync with main"; then
        echo "🚀 Pushing synced dev branch to GitHub..."
        git push origin dev
        echo "✅ Everything is up to date and in sync!"
    else
        echo "⚠️  CONFLICTS FOUND!"
        echo "Git couldn't auto-merge. Look at the red files in your sidebar."
        echo "Fix them, save, and commit to finish the sync manually."
        # We exit with an error code so the VS Code task shows a 'failed' notification
        exit 1
    fi
    ;;

  reset-dev)
    echo "☢️  Preparing to hard reset 'dev' to 'main'..."

    # Safety Check: Use --force to skip
    git update-index --refresh -q > /dev/null 2>&1
    if [[ "$2" != "--force" ]] && ! git diff-index --quiet HEAD --; then
        echo "❌ ERROR: You have uncommitted changes! Commit them or stash them first." >&2
        echo "💡 Use './manage.sh reset-dev --force' to nuke all local changes and mirror main."
        exit 1
    fi

    echo "☁️  Fetching latest from GitHub..."
    git fetch --all

    echo "🏠 Mirroring local 'main' to GitHub 'main'..."
    git checkout main
    git reset --hard origin/main

    echo "🧹 Wiping 'dev' and matching it to 'main'..."
    git checkout dev
    git reset --hard main

    echo "🚀 Force-pushing clean 'dev' to GitHub..."
    git push origin dev --force

    echo "✨ 'dev' is now a clean mirror of 'main'. The ghosts are gone!"
    ;;

  start)
    check_channel "$2"
    export HA_IMAGE_TAG="${2:-stable}"

    fresh_config

    echo "🚀 Starting Home Assistant (image tag: $HA_IMAGE_TAG)..."
    docker compose up -d || exit 1

    echo "🔗 Linking local HYXi API Development folder..."
    sleep 2
    docker exec ha_dev_hyxi pip install -e /workspaces/hyxi-cloud-api

    echo "✅ Ready at http://localhost:8123"
    ;;

  sandbox)
    # A clean sandbox with hyxi-cloud-api at the version manifest.json pins,
    # onboarded and with the integration set up from sandbox_answers.json.
    # Arguments after the channel go to sandbox_setup.py.
    check_channel "$2"
    export HA_IMAGE_TAG="${2:-stable}"

    API_VERSION="$(pinned_api_version)" || exit 1
    # Mount an empty folder where `start` mounts a hyxi-cloud-api checkout,
    # so nothing on PYTHONPATH shadows the released package installed below.
    HYXI_API_DIR="$SCRIPT_DIR/ha_testing_api"
    export HYXI_API_DIR
    rm -rf -- "$HYXI_API_DIR"
    mkdir -p -- "$HYXI_API_DIR"

    docker compose down
    fresh_config

    echo "🚀 Starting Home Assistant (image tag: $HA_IMAGE_TAG)..."
    docker compose up -d || exit 1

    # The release from PyPI, the same package Home Assistant installs for
    # users. A git tag's source isn't the same: its __version__ is only set
    # when the release is built.
    echo "📦 Installing hyxi-cloud-api==$API_VERSION (pinned in manifest.json)..."
    sleep 2
    docker exec ha_dev_hyxi pip install --quiet --root-user-action=ignore --no-deps \
      "hyxi-cloud-api==$API_VERSION" || exit 1
    INSTALLED="$(docker exec ha_dev_hyxi python3 -c \
      "import hyxi_cloud_api, importlib.metadata as m; print(m.version('hyxi-cloud-api'), hyxi_cloud_api.__version__)")"
    if [[ "$INSTALLED" != "$API_VERSION $API_VERSION" ]]; then
      echo "❌ ERROR: the container imports hyxi-cloud-api ${INSTALLED%% *}, expected $API_VERSION." >&2
      exit 1
    fi
    echo "✅ hyxi-cloud-api $API_VERSION installed"

    echo "📝 Filling in the setup screens..."
    python3 sandbox_setup.py "${@:3}" || exit 1
    ;;

  stop)
    echo "🛑 Stopping Home Assistant..."
    docker compose down
    echo "✨ Stopped."
    ;;

  restart)
    check_channel "$2"
    echo "🔄 Restarting Sandbox..."
    "$0" stop
    "$0" start "$2"
    ;;
  ruff-check)
    echo "🔍 Running Ruff Check..."
    cd .. || exit 1
    python3 -m ruff check .
    ;;
  ruff-format)
    echo "🧹 Running Ruff Format..."
    cd .. || exit 1
    python3 -m ruff format .
    ;;
  ruff-fix)
    echo "🧹 Running Ruff Fix..."
    cd .. || exit 1
    python3 -m ruff check . --fix
    ;;
  lint)
    echo "🛡️  Running Full Pre-commit Audit..."
    cd .. || exit 1
    python3 -m pre_commit run --all-files --color never
    ;;
  test-integration)
    echo "🧪 Running Integration Tests..."
    cd .. || exit 1
    HYXI_INTEGRATION_TEST="1" python3 -m pytest tests/integration -v -p no:warnings
    ;;
  *)
    printf "Usage: %s {start [stable|beta|dev]|sandbox [stable|beta|dev] [setup options]|stop|restart [stable|beta|dev]|ruff-check|ruff-format|ruff-fix|lint|test-integration}\n" "$0"
    exit 1
    ;;

esac
