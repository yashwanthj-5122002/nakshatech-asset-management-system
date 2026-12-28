#!/bin/sh
# Runs before nginx-https starts. A failure here stops that container only.
set -e
certs=/etc/nginx/certs
crt=$certs/localhost.crt
key=$certs/localhost.key

pair_ok() {
    [ -s "$crt" ] && [ -s "$key" ] &&
    [ "$(openssl x509 -in "$crt" -noout -pubkey 2>/dev/null)" = "$(openssl pkey -in "$key" -pubout 2>/dev/null)" ]
}

# Keep a valid pair; replace it when missing, broken or within 30 days of expiry.
if pair_ok && openssl x509 -in "$crt" -noout -checkend 2592000 >/dev/null; then
    exit 0
fi
echo "tls-init: creating a localhost certificate"
# Self-signed server certificate, not a CA: its key cannot sign other sites.
if (umask 077 && openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 825 \
        -keyout "$key.new" -out "$crt.new" -subj /CN=localhost \
        -addext 'subjectAltName=DNS:localhost,IP:127.0.0.1,IP:::1' \
        -addext 'basicConstraints=critical,CA:FALSE' \
        -addext 'keyUsage=critical,digitalSignature,keyEncipherment' \
        -addext 'extendedKeyUsage=serverAuth' 2>/dev/null) \
    && mv "$key.new" "$key" && mv "$crt.new" "$crt"; then
    chmod 644 "$crt"
elif pair_ok; then
    echo "tls-init: WARNING: cannot renew the certificate in $certs, using the old one"
else
    echo "tls-init: ERROR: no usable certificate and cannot write $certs"
    exit 1
fi
