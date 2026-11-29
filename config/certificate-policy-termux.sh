# Termux shell clients only; this does not change Android system/app trust.
export SSL_CERT_FILE="$PREFIX/etc/tls/cert.pem"
export REQUESTS_CA_BUNDLE="$SSL_CERT_FILE"
export CURL_CA_BUNDLE="$SSL_CERT_FILE"
export DENO_TLS_CA_STORE=system
export NODE_USE_SYSTEM_CA=1
