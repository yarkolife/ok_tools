#!/bin/sh
set -e

# Detect whether the domain is localhost or a private IP.
# No DOMAIN_NAME at all (LAN install) counts as local too: the domain config
# would render "server_name ;" and a certificate path without a name.
IS_LOCAL=false
if [ -z "${DOMAIN_NAME}" ]; then
  IS_LOCAL=true
  DOMAIN_NAME=_
  export DOMAIN_NAME
else
  if [ "${DOMAIN_NAME}" = "localhost" ] || [ "${DOMAIN_NAME}" = "127.0.0.1" ] || echo "${DOMAIN_NAME}" | grep -qE '^192\.168\.|^10\.|^172\.(1[6-9]|2[0-9]|3[01])\.'; then
    IS_LOCAL=true
  fi
fi

# If this is localhost/private IP and there are no certificates, generate HTTP-only config (no SSL).
if [ "$IS_LOCAL" = "true" ] && [ ! -f "/etc/letsencrypt/live/${DOMAIN_NAME}/fullchain.pem" ]; then
  echo "DOMAIN_NAME is localhost or local IP (${DOMAIN_NAME}) - configuring HTTP without SSL"
  
  # Generate config for localhost (without SSL).
  # First, copy the beginning of the template (events, http start, upstream).
  head -n 37 /etc/nginx/templates-custom/nginx.conf.template > /etc/nginx/nginx.conf.tmp
  
  # Then append an HTTP-only server block (no redirect to HTTPS).
  cat >> /etc/nginx/nginx.conf.tmp << 'EOF'

# HTTP server (no SSL for localhost)
server {
    listen 80 default_server;
    server_name ${DOMAIN_NAME};

    # Resolve the web container per request (Docker DNS), not once at start:
    # a recreated web container gets a new IP, and the upstream block kept the
    # old one, so nginx answered 502 until it was restarted.
    resolver 127.0.0.11 valid=10s ipv6=off;
    resolver_timeout 5s;
    set $django_upstream web:8000;
    
    # Server-only endpoints (storage agent on the host, straight to web:8000).
    location ^~ /internal/ {
        return 404;
    }

    # Health check endpoint
    location /health {
        return 200 "OK";
        add_header Content-Type text/plain;
    }
    
    # Static files
    location /static/ {
        alias /var/www/static/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }

    # Dot folders of the media (.beitraege, .rueckblick) are only served by
    # Django, with a token or a personal link.
    location ^~ /media/. {
        return 404;
    }

    # Media files
    location /media/ {
        alias /var/www/media/;
        expires 7d;
        add_header Cache-Control "public";
        # Uploaded files: never run a script from here on this site's origin.
        add_header X-Content-Type-Options "nosniff" always;
        add_header Content-Security-Policy "script-src 'none'" always;
    }

    # Video streaming with range support
    location ~ ^/admin/media_files/videofile/\d+/stream/ {
        proxy_pass http://$django_upstream$request_uri;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        
        proxy_buffering off;
        proxy_request_buffering off;
        
        proxy_connect_timeout 300s;
        proxy_send_timeout 300s;
        proxy_read_timeout 300s;
        
        proxy_set_header Range $http_range;
        proxy_set_header If-Range $http_if_range;
        proxy_http_version 1.1;
    }

    # Rate limiting for sensitive endpoints
    location ~ ^/(admin|api)/ {
        limit_req zone=api burst=10 nodelay;
        proxy_pass http://$django_upstream$request_uri;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # Login rate limiting
    location /profile/login/ {
        limit_req zone=login burst=3 nodelay;
        proxy_pass http://$django_upstream$request_uri;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # All other requests
    location / {
        proxy_pass http://$django_upstream$request_uri;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        
        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;
    }
}
}
EOF
  
  # Substitute DOMAIN_NAME in the config.
  envsubst '${DOMAIN_NAME}' < /etc/nginx/nginx.conf.tmp > /etc/nginx/nginx.conf
  rm -f /etc/nginx/nginx.conf.tmp
else
  # For real domains, use the standard template config.
  envsubst '${DOMAIN_NAME}' < /etc/nginx/templates-custom/nginx.conf.template > /etc/nginx/nginx.conf
  
  # Wait for certificates for real domains.
  if [ -n "${DOMAIN_NAME}" ] && [ "$IS_LOCAL" = "false" ]; then
    until [ -f /etc/letsencrypt/live/${DOMAIN_NAME}/fullchain.pem ]; do
      echo "Waiting for Certbot to create certificates for ${DOMAIN_NAME}..."
      sleep 5
    done
    echo "Certificates found. Nginx configuration ready."
  fi
fi

# Remove default conf.d files because we use a full nginx.conf.
rm -f /etc/nginx/conf.d/default.conf || true
rm -f /etc/nginx/conf.d/nginx.conf || true