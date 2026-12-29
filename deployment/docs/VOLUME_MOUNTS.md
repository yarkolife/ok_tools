# Volume Mounts Configuration

This document explains how to configure custom volume mounts (e.g., NAS storage) for Docker containers without modifying git-tracked files.

> **Network shares can now be set up in the admin.** A superuser enters the
> share under *Speicherorte -> Verbindung* (address, user, password); the
> storage agent on the server mounts it under `/srv/oktools/volumes/<name>`,
> checks it every minute and reports its state back. Nothing in `fstab` or
> `.env`, no container restart. One-time server setup:
> `sudo deployment/scripts/install-storage-agent.sh` (update.sh runs it when
> passwordless sudo is available). See `media_files/storage_mounts.py` and
> `deployment/storage/oktools-storage.py`.
>
> A directory of the server itself (another disk) can only be used below
> `/mnt` or `/media`. Other places are allowed by root on the server, one
> absolute path per line in `/etc/oktools/storage-roots` (owner root, not
> writable for others). The agent refuses everything else, also through
> symlinks, and the admin shows why. Directories already in use when the
> agent is updated are entered there automatically.
>
> This document describes the old way, mounting by hand. It keeps working
> for storages already mounted like this (NAS_MOUNT_PATH, CUSTOM_MOUNT_*).

## Overview

The base `docker-compose.yml` files (`docker-compose.production.yml` and `docker-compose.production.no-nginx.yml`) are universal and stored in git. Individual server-specific volume mounts are configured via `docker-compose.override.yml`, which is **not** tracked in git.

## How It Works

1. **Base configuration** (`docker-compose.yml`): Contains standard mounts (static files, media, logs, backups)
2. **Override file** (`docker-compose.override.yml`): Auto-generated from `.env` variables, contains server-specific mounts
3. **Docker Compose**: Automatically merges both files when running commands

## Configuration

### Step 1: Check What's Mounted on Your Server

```bash
# Check mounted filesystems
mount | grep -E "^/dev|^/mnt"

# Check specific mount point (e.g., NAS)
ls -la /mnt/nas

# Check if mount is persistent (in /etc/fstab)
cat /etc/fstab | grep nas
```

### Step 2: Configure in `.env` File

Edit your `.env` file in the production directory and add:

```bash
# NAS mount (most common use case)
NAS_MOUNT_PATH=/mnt/nas
NAS_MOUNT_MODE=ro

# Custom mounts (optional, for additional storage)
CUSTOM_MOUNT_1_PATH=/mnt/storage1
CUSTOM_MOUNT_1_CONTAINER_PATH=/mnt/storage1
CUSTOM_MOUNT_1_MODE=ro
CUSTOM_MOUNT_1_SERVICES=web,celery_worker,celery_download_worker,celery_render_worker,celery_copy_worker,celery_anchor_render_worker

CUSTOM_MOUNT_2_PATH=/mnt/storage2
CUSTOM_MOUNT_2_CONTAINER_PATH=/mnt/storage2
CUSTOM_MOUNT_2_MODE=rw
CUSTOM_MOUNT_2_SERVICES=web
```

**Variables:**
- `NAS_MOUNT_PATH`: Host path to mount (e.g., `/mnt/nas`)
- `NAS_MOUNT_MODE`: Mount mode (`ro` for read-only, `rw` for read-write)
- `CUSTOM_MOUNT_N_PATH`: Host path for custom mount #N
- `CUSTOM_MOUNT_N_CONTAINER_PATH`: Path inside container
- `CUSTOM_MOUNT_N_MODE`: Mount mode (`ro` or `rw`)
- `CUSTOM_MOUNT_N_SERVICES`: Comma-separated list of services (e.g., `web,celery_worker,celery_copy_worker`)

**Note:** Leave variables empty or unset if you don't need that mount.

### Step 3: Generate Override File

The override file is automatically generated during installation and updates. To regenerate manually:

```bash
cd /path/to/production/directory
./deployment/scripts/generate-override.sh
```

Or from the project directory:

```bash
cd /path/to/ok_tools_v3
bash deployment/scripts/generate-override.sh
```

### Step 4: Apply Changes

After generating the override file, restart containers:

```bash
cd /path/to/production/directory
docker compose down
docker compose up -d
```

Or use the update script:

```bash
./update.sh
```

## Example: Mounting NAS Storage

### Server Setup (One-Time)

1. **Keep the password out of `/etc/fstab`** (that file is readable by every
   user) - put it in a file only root can read:
   ```bash
   sudo install -d -m 700 /etc/oktools-mounts
   sudo tee /etc/oktools-mounts/nas.cred >/dev/null <<'EOF'
   username=user
   password=pass
   EOF
   sudo chmod 600 /etc/oktools-mounts/nas.cred
   ```

2. **Make the mount persistent** (add to `/etc/fstab`, one line):
   ```
   //nas-server/share /mnt/nas cifs credentials=/etc/oktools-mounts/nas.cred,uid=1000,gid=1000,file_mode=0664,dir_mode=0775,iocharset=utf8,soft,echo_interval=15,_netdev,nofail 0 0
   ```
   - `uid`/`gid`: `USER_UID`/`USER_GID` of the `.env` (the user the containers run as).
   - `soft,echo_interval=15`: when the NAS is gone, reads fail after about half
     a minute instead of hanging copies and scans for ever.
   - `_netdev,nofail`: wait for the network at boot, and do not hold up the
     boot when the NAS is off.
   - For NFS: `nas:/export /mnt/nas nfs soft,timeo=100,retrans=3,_netdev,nofail 0 0`.

3. **Mount it now**:
   ```bash
   sudo mkdir -p /mnt/nas && sudo mount /mnt/nas
   ```

### Application Configuration

1. **Add to `.env`**:
   ```bash
   NAS_MOUNT_PATH=/mnt/nas
   NAS_MOUNT_MODE=ro
   ```

2. **Generate override**:
   ```bash
   ./deployment/scripts/generate-override.sh
   ```

3. **Restart containers**:
   ```bash
   docker compose down && docker compose up -d
   ```

4. **Verify mount**:
   ```bash
   docker compose exec web ls -la /mnt/nas
   ```

## Troubleshooting

### Override File Not Generated

- Check that `.env` file exists and is readable
- Verify `generate-override.sh` script exists and is executable
- Check script output for errors

### Mount Not Visible in Container

- Verify host path exists and is accessible
- Check Docker Compose logs: `docker compose logs web`
- Verify override file was generated: `cat docker-compose.override.yml`
- Check if containers were restarted after generating override

### Permission Denied

- Ensure host mount has correct permissions
- Check that user running Docker has access to mount point
- For CIFS mounts, verify `uid` and `gid` options in `/etc/fstab`

### Mount Path Doesn't Exist

The script will warn if the host path doesn't exist, but will still create the override file. Ensure the path exists before starting containers, or Docker will fail to start.

## File Locations

- **Base compose files**: `deployment/docker-compose.production.yml`, `deployment/docker-compose.production.no-nginx.yml`
- **Override file**: `docker-compose.override.yml` (in production directory, not in git)
- **Generator script**: `deployment/scripts/generate-override.sh`
- **Environment template**: `deployment/configs/*.env.template`

## Notes

- The override file is **auto-generated** - do not edit it manually
- Changes to `.env` require regenerating the override file
- The override file is **not tracked in git** (in `.gitignore`)
- Docker Compose automatically uses `docker-compose.override.yml` if it exists
- Multiple custom mounts are supported (up to 10 via `CUSTOM_MOUNT_1` through `CUSTOM_MOUNT_10`)
