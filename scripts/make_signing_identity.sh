#!/bin/bash
# Create a self-signed code-signing identity named "Skyfall Local Signing" in
# your login keychain, so rebuilt copies of Skyfall.app keep their macOS
# permission grants. Run once. macOS may ask for your login password.
#
# To remove it later: open Keychain Access, search for "Skyfall Local Signing",
# and delete the certificate and its private key.
set -euo pipefail

NAME="Skyfall Local Signing"
if security find-identity -p codesigning | grep -q "\"$NAME\""; then
    echo "Identity already exists: $NAME"
    exit 0
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS="$(openssl rand -hex 16)"

cat > "$TMP/cert.conf" <<CONF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $NAME
[ext]
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
basicConstraints = critical, CA:false
CONF

openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
    -keyout "$TMP/key.pem" -out "$TMP/cert.pem" -config "$TMP/cert.conf" 2>/dev/null
openssl pkcs12 -export -legacy -inkey "$TMP/key.pem" -in "$TMP/cert.pem" \
    -name "$NAME" -out "$TMP/identity.p12" -passout "pass:$PASS" 2>/dev/null \
  || openssl pkcs12 -export -inkey "$TMP/key.pem" -in "$TMP/cert.pem" \
    -name "$NAME" -out "$TMP/identity.p12" -passout "pass:$PASS"

# -T limits use of the private key to codesign.
security import "$TMP/identity.p12" -k "$HOME/Library/Keychains/login.keychain-db" \
    -P "$PASS" -T /usr/bin/codesign
echo "Created: $NAME"
echo "Now run scripts/make_app.sh. The first signing may ask to allow codesign to use the key."
