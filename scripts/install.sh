#!/bin/sh
# Instala a release compatível do Passe1. O script Python seleciona o wheel.
# Com o cosign instalado, confere a assinatura Sigstore do install.py antes de rodá-lo.
set -eu
command -v python3 >/dev/null 2>&1 || { echo 'Instale Python 3 para continuar.' >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { echo 'Instale curl para continuar.' >&2; exit 1; }
pasta=$(mktemp -d)
trap 'rm -rf "$pasta"' EXIT HUP INT TERM
base='https://github.com/Passe-1/passe1-cli/releases/latest/download'
arquivo="$pasta/install.py"
curl -fsSL "$base/install.py" -o "$arquivo"
if command -v cosign >/dev/null 2>&1; then
    if curl -fsSL "$base/SHA256SUMS" -o "$pasta/SHA256SUMS" && curl -fsSL "$base/SHA256SUMS.sigstore.json" -o "$pasta/SHA256SUMS.sigstore.json"; then
        cosign verify-blob --bundle "$pasta/SHA256SUMS.sigstore.json" \
            --certificate-identity-regexp '^https://github\.com/Passe-1/passe1-cli/\.github/workflows/release\.yml@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+$' \
            --certificate-oidc-issuer 'https://token.actions.githubusercontent.com' "$pasta/SHA256SUMS" >/dev/null 2>&1 \
            || { echo 'Assinatura da release inválida; nada foi executado.' >&2; exit 1; }
        esperado=$(awk '$2 == "install.py" || $2 == "*install.py" { print $1 }' "$pasta/SHA256SUMS")
        real=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$arquivo")
        [ -n "$esperado" ] && [ "$esperado" = "$real" ] || { echo 'O install.py não confere com a release assinada.' >&2; exit 1; }
        echo 'Assinatura Sigstore do instalador verificada.'
    else
        echo 'Release sem assinatura publicada; seguindo sem verificar o instalador.' >&2
    fi
fi
python3 "$arquivo"
