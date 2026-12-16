# Saves API keys from the clipboard as Windows user environment variables.
# TRIAGE_ prefix: a global ANTHROPIC_API_KEY could redirect Claude Code billing to this key.
# Map to the standard names only in the process that runs the study.
# Keys are never printed or written into this folder.
$providers = @(
    @{ Label = 'Anthropic (Claude)'; Name = 'TRIAGE_ANTHROPIC_API_KEY'; Pattern = '^sk-ant-\S{20,}$' },
    @{ Label = 'OpenAI';             Name = 'TRIAGE_OPENAI_API_KEY';    Pattern = '^sk-(?!ant-)\S{20,}$' },
    @{ Label = 'Google Gemini';      Name = 'TRIAGE_GEMINI_API_KEY';    Pattern = '^(?!sk-)\S{30,}$' }
)
foreach ($p in $providers) {
    if ([Environment]::GetEnvironmentVariable($p.Name, 'User')) {
        Write-Host "$($p.Label): already saved" -ForegroundColor Green
        continue
    }
    while ($true) {
        Write-Host ''
        $answer = Read-Host "$($p.Label): copy the key in your browser, then press Enter here (or type s to skip)"
        if ($answer.Trim() -eq 's') { Write-Host '  skipped'; break }
        $value = "$(Get-Clipboard -Raw)".Trim()
        if ($value -match $p.Pattern) {
            [Environment]::SetEnvironmentVariable($p.Name, $value, 'User')
            Write-Host '  SAVED' -ForegroundColor Green
            break
        }
        Write-Host "  The clipboard doesn't look like this key. Copy it again and retry." -ForegroundColor Yellow
    }
}
Read-Host 'Done. Press Enter to close' | Out-Null
