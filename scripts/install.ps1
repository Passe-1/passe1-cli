$ErrorActionPreference = 'Stop'
$pasta = Join-Path ([System.IO.Path]::GetTempPath()) ([System.IO.Path]::GetRandomFileName())
New-Item -ItemType Directory -Path $pasta | Out-Null
$arquivo = Join-Path $pasta 'install.py'
try {
    $base = 'https://github.com/Passe-1/passe1-cli/releases/latest/download'
    Invoke-WebRequest -Uri "$base/install.py" -OutFile $arquivo
    # Com o cosign instalado, confere a assinatura Sigstore do install.py antes de rodá-lo.
    if (Get-Command cosign -ErrorAction SilentlyContinue) {
        $sums = Join-Path $pasta 'SHA256SUMS'
        $bundle = Join-Path $pasta 'SHA256SUMS.sigstore.json'
        $assinada = $true
        try {
            Invoke-WebRequest -Uri "$base/SHA256SUMS" -OutFile $sums
            Invoke-WebRequest -Uri "$base/SHA256SUMS.sigstore.json" -OutFile $bundle
        } catch {
            $assinada = $false
            Write-Warning 'Release sem assinatura publicada; seguindo sem verificar o instalador.'
        }
        if ($assinada) {
            & cosign verify-blob --bundle $bundle --certificate-identity-regexp '^https://github\.com/Passe-1/passe1-cli/\.github/workflows/release\.yml@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+$' --certificate-oidc-issuer 'https://token.actions.githubusercontent.com' $sums *> $null
            if ($LASTEXITCODE -ne 0) { throw 'Assinatura da release inválida; nada foi executado.' }
            $esperado = (Get-Content $sums | Where-Object { $_ -match '^([0-9a-f]{64}) [ *]?install\.py$' } | ForEach-Object { $Matches[1] } | Select-Object -First 1)
            $real = (Get-FileHash -Algorithm SHA256 -LiteralPath $arquivo).Hash.ToLower()
            if (-not $esperado -or $esperado -ne $real) { throw 'O install.py não confere com a release assinada.' }
            Write-Host 'Assinatura Sigstore do instalador verificada.'
        }
    }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 $arquivo
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python $arquivo
    } else {
        throw 'Instale Python 3 para continuar.'
    }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Remove-Item -LiteralPath $pasta -Recurse -Force -ErrorAction SilentlyContinue
}
