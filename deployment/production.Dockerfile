FROM python:3.12-slim

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    postgresql-client \
    libfreetype6-dev \
    libjpeg62-turbo-dev \
    libpng-dev \
    libart-2.0-dev \
    libffi-dev \
    libssl-dev \
    libxml2-dev \
    libxslt1-dev \
    zlib1g-dev \
    pdftk \
    gettext \
    cron \
    liblcms2-dev \
    libopenjp2-7-dev \
    libtiff5-dev \
    libwebp-dev \
    xz-utils \
    procps \
    fontconfig \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libpangocairo-1.0-0 \
    libcairo2 \
    libharfbuzz-subset0 \
    libmediainfo-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# ffmpeg: static build instead of Debian's package. Debian 13 ships 7.1,
# which cannot decode codecs that editing programs export by now (APV from
# DaVinci Resolve, decoder since ffmpeg 8.0).
# Pinned build, so every image gets the same ffmpeg and a changed file fails
# the build. FFmpeg-Builds (formerly BtbN) keeps daily builds about two weeks,
# the build of a month's last day about two years: pin only those, and take
# the sha256 from the release's checksums.sha256.
# Packages that used to come in only as dependencies of Debian's ffmpeg are
# listed above: procps for the Celery healthchecks (`ps aux`), fontconfig,
# pango, cairo and harfbuzz for WeasyPrint (PDF) and cairosvg.
ARG FFMPEG_URL=https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45/ffmpeg-n8.1.3-1018-g945159fc5b-linux64-gpl-8.1.tar.xz
ARG FFMPEG_SHA256=3bd3f0fbc19de29dc1ab395ca8539cd4f202d6a95be6a7ff7a8e2ddb966f92da
RUN mkdir -p /opt/ffmpeg \
    && curl -fsSL -o /tmp/ffmpeg.tar.xz "$FFMPEG_URL" \
    && echo "$FFMPEG_SHA256  /tmp/ffmpeg.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/ffmpeg.tar.xz -C /opt/ffmpeg --strip-components=1 \
    && rm /tmp/ffmpeg.tar.xz \
    && ln -sf /opt/ffmpeg/bin/ffmpeg /usr/local/bin/ffmpeg \
    && ln -sf /opt/ffmpeg/bin/ffprobe /usr/local/bin/ffprobe \
    && rm -rf /opt/ffmpeg/doc /opt/ffmpeg/man \
    && ffmpeg -hide_banner -version | head -1 \
    && ffmpeg -hide_banner -decoders | grep -q ' apv '

# Fix libmediainfo library path
RUN ldconfig

# Set up the working directory
WORKDIR /app

# Copy the requirements file
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir --upgrade pip setuptools wheel
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir gunicorn==27.0.1

# Copy the application code
COPY . .

# Create directories for static files and media
RUN mkdir -p /app/staticfiles /app/media

# Build arguments for user UID/GID (default to 1000 if not provided)
ARG USER_UID=1000
ARG USER_GID=1000

# Create a non-root user for security with configurable UID/GID
# This allows matching the host user's UID/GID for proper file permissions
# Remove existing user/group if they exist with different UID/GID
RUN if getent group app > /dev/null 2>&1; then \
        groupdel app || true; \
    fi && \
    if getent passwd app > /dev/null 2>&1; then \
        userdel app || true; \
    fi && \
    groupadd --gid ${USER_GID} app && \
    useradd --create-home --shell /bin/bash --uid ${USER_UID} --gid ${USER_GID} app && \
    chown -R app:app /app

# Make entrypoints executable
RUN chmod +x /app/deployment/entrypoint.production.sh
RUN chmod +x /app/deployment/entrypoint.celery.sh

# Drop root for every container built from this image (CIS Docker 4.1).
# The entrypoints only need write access to /app, which is chowned above, and
# gunicorn binds 8000, so no privileged port is involved. The celery services
# already ran as this user via `user: app` in compose.
USER app

# Expose the correct port
EXPOSE 8000



# Command to run with production entrypoint
CMD ["/app/deployment/entrypoint.production.sh"]