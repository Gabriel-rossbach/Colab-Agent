FROM caddy:2-alpine
COPY frontend/web /srv
COPY deploy/Caddyfile /etc/caddy/Caddyfile
EXPOSE 80 443
