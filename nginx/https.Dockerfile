# Image for the nginx-https service only. The existing nginx service does not use it.
FROM nginx:1.30.8-alpine
RUN apk add --no-cache openssl
COPY https-local.conf /etc/nginx/conf.d/default.conf
COPY tls-init.sh /docker-entrypoint.d/40-tls-init.sh
RUN chmod +x /docker-entrypoint.d/40-tls-init.sh
