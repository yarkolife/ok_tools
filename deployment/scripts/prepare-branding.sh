#!/bin/bash
# Server branding (logo.png, favicon.ico) lives outside git, in
# $PRODUCTION_DIR/custom/img/. generate-override.sh mounts that folder into
# web as /app/branding/img; settings.STATICFILES_DIRS puts it before the app
# files, so collectstatic serves the server's logo instead of the default.
#
# Earlier versions copied the logo into ok_tools/static/img/ in the git
# checkout. That left the checkout modified ("git status" not clean), which
# blocks updates by tag. This script moves such a logo to custom/img/ once
# and restores the files in git. Safe to run on every install and update.
#
# Usage: prepare-branding.sh PROJECT_DIR PRODUCTION_DIR

set -u

PROJECT_DIR="${1:?PROJECT_DIR missing}"
PRODUCTION_DIR="${2:?PRODUCTION_DIR missing}"
CUSTOM_DIR="$PRODUCTION_DIR/custom/img"
REPO_IMG="ok_tools/static/img"
# Set after the first run: from then on custom/img/ alone decides, so a logo
# removed from there is not brought back from the collected static files.
MIGRATED="$PRODUCTION_DIR/custom/.branding-moved-out-of-git"

mkdir -p "$CUSTOM_DIR" 2>/dev/null || {
    echo "⚠ Cannot create $CUSTOM_DIR - server logo not prepared"
    exit 0
}

in_git() {
    git -C "$PROJECT_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1
}

for name in logo.png favicon.ico; do
    tracked="$REPO_IMG/$name"
    repo_file="$PROJECT_DIR/$tracked"
    custom_file="$CUSTOM_DIR/$name"

    # 1. A logo copied into the checkout by an older version: keep it as the
    #    server's logo (unless one is set already), then restore git's file.
    if in_git && ! git -C "$PROJECT_DIR" diff --quiet -- "$tracked" 2>/dev/null; then
        if [ ! -f "$custom_file" ]; then
            cp -p "$repo_file" "$custom_file" \
                && echo "✓ $name: server logo moved from the git checkout to $custom_file"
        fi
        if git -C "$PROJECT_DIR" checkout -- "$tracked" 2>/dev/null; then
            echo "✓ $name: default file in git restored"
        else
            echo "⚠ $name: could not restore $tracked in git"
        fi
    fi

    # 2. First run only: a logo found only in the collected static files
    #    (put there by hand, or by an older version from a custom/img that
    #    was emptied since) is kept when it differs from the default.
    collected="$PRODUCTION_DIR/data/static/img/$name"
    if [ ! -f "$MIGRATED" ] && [ ! -f "$custom_file" ] && [ -f "$collected" ] \
            && [ -f "$repo_file" ] && ! cmp -s "$collected" "$repo_file"; then
        cp -p "$collected" "$custom_file" \
            && echo "✓ $name: server logo taken from data/static/img/ into $custom_file"
    fi

    if [ -f "$custom_file" ]; then
        echo "✓ $name: server's own ($custom_file)"
    else
        echo "ℹ $name: default from the repository"
    fi
done
touch "$MIGRATED" 2>/dev/null || true
exit 0
