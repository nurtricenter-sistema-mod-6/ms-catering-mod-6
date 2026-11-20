# incoherencias-abiertas.ps1 - SessionStart
# Lists the open entries of INCOHERENCIAS.md at the root of this repository.
# The file only exists once the first inconsistency is registered (skill /incoherencia).
$archivo = Join-Path $PSScriptRoot '..\..\INCOHERENCIAS.md'
if (-not (Test-Path $archivo)) { exit 0 }

# The template inside <!-- --> uses the same field names as a real entry: drop it before parsing.
$contenido = [regex]::Replace((Get-Content -Path $archivo -Raw -Encoding UTF8), '(?s)<!--.*?-->', '')

$entradas = [regex]::Matches($contenido, '(?ms)^### (?<titulo>[^\r\n]+)(?<cuerpo>.*?)(?=^#{2,3} |\z)')
$abiertas = @($entradas | Where-Object { $_.Groups['cuerpo'].Value -match 'Estado:\*\*\s*ABIERTA' } |
    ForEach-Object { '- ' + $_.Groups['titulo'].Value.Trim() })

if ($abiertas.Count -gt 0) {
    @{
        hookSpecificOutput = @{
            hookEventName     = 'SessionStart'
            additionalContext = "ATENCION: hay $($abiertas.Count) incoherencia(s) ABIERTA(s) en INCOHERENCIAS.md:`n$($abiertas -join "`n")`nLeelas antes de escribir codigo que dependa de esos puntos. Solo el usuario las resuelve (CLAUDE.md, protocolo de incoherencias)."
        }
    } | ConvertTo-Json -Depth 5
}
exit 0
