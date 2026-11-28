#!/bin/bash
# Install the storage agent: the server mounts the network shares and disks a
# superuser sets up in the admin (Speicherorte -> Verbindung) and reports
# their state back. See deployment/storage/oktools-storage.py and
# media_files/storage_mounts.py.
#
# What it does (idempotent, safe to run on every update):
#   1. installs cifs-utils and nfs-common (apt) when missing;
#   2. adds a random STORAGE_AGENT_TOKEN to the production .env when missing;
#   3. copies the agent to /usr/local/lib/oktools/oktools-storage.py, root-owned
#      (the timer runs as root and must never run a file the deploy user can
#      edit in the repo checkout);
#   4. creates /srv/oktools/volumes and enables oktools-storage-sync.timer
#      (every minute).
#
# The containers see the storages through the line
#   - /srv/oktools/volumes:/srv/oktools/volumes:rslave
# of docker-compose.yml; they pick up that line and a new token only when they
# are recreated (update.sh, or "docker compose up -d" in the production dir).
#
# Storages mounted by hand (fstab, NAS_MOUNT_PATH / CUSTOM_MOUNT_* in .env)
# are not touched.
#
# Run as root:
#   sudo deployment/scripts/install-storage-agent.sh
#
# Environment overrides:
#   PRODUCTION_DIR   Path to the production dir (default: ../ok_tools_production)
#   SKIP_PACKAGES=1  Do not install cifs-utils / nfs-common
#   SKIP_PROPAGATION_CHECK=1  Do not check the mount propagation (tests only)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$(dirname "$SCRIPT_DIR")")"
AGENT_SRC="$PROJECT_DIR/deployment/storage/oktools-storage.py"
AGENT_DEST="/usr/local/lib/oktools/oktools-storage.py"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1" >&2; }

if [ "$(id -u)" -ne 0 ]; then
    error "This script must be run as root (use sudo)."
    exit 1
fi

if [ -z "${PRODUCTION_DIR:-}" ]; then
    PRODUCTION_DIR="$(dirname "$PROJECT_DIR")/ok_tools_production"
fi
ENV_FILE="$PRODUCTION_DIR/.env"
if [ ! -f "$ENV_FILE" ]; then
    error ".env not found at $ENV_FILE - run install.sh first or set PRODUCTION_DIR."
    exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
    error "python3 is needed on the server for the storage agent."
    exit 1
fi

# --- 0. mount propagation --------------------------------------------------------
# The containers bind the volumes root with rslave. Docker refuses that (and
# the containers do not start) when the mount it lies on is private - e.g. in
# some LXC containers. Stop before the token is written: without the token
# generate-override.sh adds no volumes line and nothing changes.
VOLUMES_ROOT=$(grep -E '^STORAGE_VOLUMES_ROOT=' "$ENV_FILE" | tail -1 | cut -d'=' -f2- || true)
VOLUMES_ROOT=${VOLUMES_ROOT:-/srv/oktools/volumes}
install -d -m 0755 "$VOLUMES_ROOT"
if [ "${SKIP_PROPAGATION_CHECK:-0}" != "1" ] && command -v findmnt >/dev/null 2>&1; then
    propagation=$(findmnt -no PROPAGATION -T "$VOLUMES_ROOT" 2>/dev/null | head -1 || true)
    if [[ "$propagation" == *private* ]]; then
        error "The mount holding $VOLUMES_ROOT is private (propagation: $propagation)."
        error "Mounted shares would not reach the containers, and Docker refuses rslave."
        error "Fix: sudo mount --make-rshared / (and make it permanent), then run this again."
        exit 1
    fi
fi

# --- 1. mount helpers ----------------------------------------------------------
if [ "${SKIP_PACKAGES:-0}" != "1" ]; then
    missing=()
    command -v mount.cifs >/dev/null 2>&1 || [ -x /sbin/mount.cifs ] || missing+=(cifs-utils)
    command -v mount.nfs >/dev/null 2>&1 || [ -x /sbin/mount.nfs ] || missing+=(nfs-common)
    if [ ${#missing[@]} -gt 0 ]; then
        if command -v apt-get >/dev/null 2>&1; then
            info "Installing ${missing[*]}..."
            DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${missing[@]}" \
                || warn "Could not install ${missing[*]} - install them by hand."
        else
            warn "Install ${missing[*]} by hand (no apt-get here)."
        fi
    fi
fi

# --- 2. token ------------------------------------------------------------------
if ! grep -qE '^STORAGE_AGENT_TOKEN=.+' "$ENV_FILE"; then
    token=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
    owner=$(stat -c '%u:%g' "$ENV_FILE")
    tmp=$(mktemp)
    grep -v '^STORAGE_AGENT_TOKEN=' "$ENV_FILE" > "$tmp" || true
    {
        echo ""
        echo "# Storage agent (deployment/storage/oktools-storage.py): shared secret"
        echo "STORAGE_AGENT_TOKEN=$token"
    } >> "$tmp"
    cat "$tmp" > "$ENV_FILE"
    rm -f "$tmp"
    chown "$owner" "$ENV_FILE"
    info "STORAGE_AGENT_TOKEN added to $ENV_FILE (the containers need a recreate to see it)."
fi

# --- 3. agent copy -------------------------------------------------------------
install -d -m 0755 -o root -g root "$(dirname "$AGENT_DEST")"
install -m 0755 -o root -g root "$AGENT_SRC" "$AGENT_DEST"
info "Agent installed: $AGENT_DEST"

# --- 4. directories + timer ----------------------------------------------------
python3 "$AGENT_DEST" install --env "$ENV_FILE"

info "Done. Shares set up in the admin are mounted under /srv/oktools/volumes within a minute."
info "Log: /var/log/oktools-storage.log   State: sudo $AGENT_DEST status"
