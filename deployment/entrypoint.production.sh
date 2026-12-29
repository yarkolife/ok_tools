#!/bin/bash
set -e

# Production entrypoint for OK Tools Docker container

echo "Starting OK Tools production entrypoint..."

# Load legacy config file if it exists and is not a comment
if [ -n "$OKTOOLS_CONFIG_FILE" ] && [[ "$OKTOOLS_CONFIG_FILE" != \#* ]] && [ -f "$OKTOOLS_CONFIG_FILE" ]; then
    echo "Loading legacy config file: $OKTOOLS_CONFIG_FILE"
    set -o allexport
    source "$OKTOOLS_CONFIG_FILE"
    set +o allexport
else
    echo "No valid legacy config file found, continuing with environment variables."
fi

# Wait for database to be ready before running migrations
# The docker-compose depends_on healthcheck can pass before PostgreSQL
# fully accepts operations, causing a race condition on startup.
echo "Waiting for database to be ready..."
MAX_RETRIES=30
RETRY_COUNT=0
until python -c "
import os, sys, time
import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', os.environ.get('DJANGO_SETTINGS_MODULE', 'ok_tools.settings'))
django.setup()
from django.db import connection
try:
    connection.ensure_connection()
    connection.close()
    sys.exit(0)
except Exception as e:
    print(f'Database not ready: {e}', file=sys.stderr)
    sys.exit(1)
" 2>/dev/null; do
    RETRY_COUNT=$((RETRY_COUNT + 1))
    if [ $RETRY_COUNT -ge $MAX_RETRIES ]; then
        echo "ERROR: Could not connect to database after $MAX_RETRIES attempts. Exiting." >&2
        exit 1
    fi
    echo "Database not ready yet (attempt $RETRY_COUNT/$MAX_RETRIES), retrying in 2 seconds..."
    sleep 2
done
echo "Database is ready!"

# Run database migrations
echo "Running database migrations..."
python manage.py migrate --noinput

# Compile translation messages
echo "Compiling translation messages..."
python manage.py compilemessages || echo "Warning: Failed to compile translation messages, continuing anyway..."

# Collect static files
echo "Collecting static files..."
# The server's logo/favicon (/app/branding/img) may have been replaced by an
# older file or removed again; collectstatic only copies a source newer than
# the collected file, so drop the collected copies and let it take them anew.
STATIC_DIR="$(python -c 'import os; os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ok_tools.settings"); from django.conf import settings; print(settings.STATIC_ROOT)' 2>/dev/null || true)"
if [ -n "$STATIC_DIR" ]; then
    rm -f "$STATIC_DIR/img/logo.png" "$STATIC_DIR/img/favicon.ico"
fi
python manage.py collectstatic --noinput

# Create the first superuser. Only while there is none: otherwise a renamed or
# removed account came back at every start with the password from .env. Remove
# SUPERUSER_PASSWORD from .env after the first start.
if [ -n "$SUPERUSER_EMAIL" ] && [ -n "$SUPERUSER_PASSWORD" ]; then
    echo "Creating the first superuser if there is none..."
    python manage.py shell << 'END'
import os
from django.contrib.auth import get_user_model
User = get_user_model()
email = os.environ['SUPERUSER_EMAIL']
if User.objects.filter(is_superuser=True, is_active=True).exists():
    print('A superuser exists already - SUPERUSER_PASSWORD can be removed from .env')
elif User.objects.filter(email__iexact=email).exists():
    print('SUPERUSER_EMAIL belongs to an account without superuser rights - nothing changed')
else:
    User.objects.create_superuser(email=email, password=os.environ['SUPERUSER_PASSWORD'])
    print('First superuser created')
END
fi

# Setup organizations
echo "Setting up organizations..."
python manage.py setup_organizations || true

# Migrate module configs from env to database (one-time migration for empty/default values)
echo "Migrating module configs from environment variables (if empty/default in DB)..."
python manage.py migrate_module_configs || echo "Warning: Failed to migrate module configs, continuing anyway..."

# Setup Celery Beat periodic tasks
echo "Setting up Celery Beat periodic tasks..."
python manage.py setup_periodic_tasks || echo "Warning: Failed to setup periodic tasks, continuing anyway..."

# Start gunicorn
echo "Starting gunicorn..."
exec gunicorn \
    --bind 0.0.0.0:8000 \
    --workers ${GUNICORN_WORKERS:-4} \
    --threads ${GUNICORN_THREADS:-2} \
    --worker-class gthread \
    --timeout ${GUNICORN_TIMEOUT:-120} \
    --keep-alive 75 \
    --max-requests ${GUNICORN_MAX_REQUESTS:-1000} \
    --max-requests-jitter ${GUNICORN_MAX_REQUESTS_JITTER:-100} \
    --access-logfile - \
    --error-logfile - \
    --log-level ${LOG_LEVEL:-info} \
    ok_tools.wsgi:application