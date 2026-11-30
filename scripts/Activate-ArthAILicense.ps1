<#
.SYNOPSIS
    Activates an ArthAI / claude-agents license key on Windows.

.DESCRIPTION
    PowerShell equivalent of `npx @arthai/agents activate <key>`. Posts the key
    and a machine fingerprint to the license worker, then writes the key to
    %USERPROFILE%\.arthai\license (user-only ACL) plus a validation cache so
    the first install does not re-hit the network.

    Mirrors the activation flow in bin/cli.js so any of the three clients —
    Node CLI, bash install.sh, this script — produce the same state on disk.

.PARAMETER Key
    The license key, in the format ARTH-XXXX-XXXX-XXXX-XXXX
    (uppercase letters and digits only).

.PARAMETER WorkerUrl
    Override the license worker base URL. Defaults to the production worker.

.EXAMPLE
    .\Activate-ArthAILicense.ps1 ARTH-ABCD-1234-EFGH-5678

.EXAMPLE
    .\Activate-ArthAILicense.ps1 -Key ARTH-ABCD-1234-EFGH-5678

.NOTES
    Requires PowerShell 5.1 or later (ships with Windows 10/11).
    Network calls use Invoke-RestMethod — no curl or Node required.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Key,

    [Parameter()]
    [string]$WorkerUrl = 'https://license-worker.muddassar-shaikh.workers.dev'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$KeyPattern = '^ARTH-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$'
$ArthAIDir  = Join-Path $env:USERPROFILE '.arthai'
$LicenseFile = Join-Path $ArthAIDir 'license'
$CacheFile   = Join-Path $ArthAIDir 'validation-cache'

function Get-Sha256Hex {
    param([Parameter(Mandatory)][string]$Text)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        $hash  = $sha.ComputeHash($bytes)
        return ([System.BitConverter]::ToString($hash) -replace '-', '').ToLowerInvariant()
    }
    finally {
        $sha.Dispose()
    }
}

function Get-MachineId {
    # Match bin/cli.js: sha256(os.hostname() + (USER || USERNAME))
    # On Windows, os.hostname() === $env:COMPUTERNAME and USERNAME is set.
    $hostname = $env:COMPUTERNAME
    $username = if ($env:USER) { $env:USER } elseif ($env:USERNAME) { $env:USERNAME } else { '' }
    return Get-Sha256Hex -Text ($hostname + $username)
}

function Set-UserOnlyAcl {
    # Best-effort equivalent of chmod 600: grant FullControl to the current
    # user, strip inherited rights so other accounts can't read the key.
    param([Parameter(Mandatory)][string]$Path)
    try {
        $acl = Get-Acl -Path $Path
        $acl.SetAccessRuleProtection($true, $false)
        # Materialize to an array first — RemoveAccessRule mutates the live
        # collection, so iterating $acl.Access directly skips entries.
        $existing = @($acl.Access)
        foreach ($rule in $existing) { [void]$acl.RemoveAccessRule($rule) }
        $self = New-Object System.Security.AccessControl.FileSystemAccessRule(
            [System.Security.Principal.WindowsIdentity]::GetCurrent().User,
            'FullControl',
            'Allow'
        )
        $acl.AddAccessRule($self)
        Set-Acl -Path $Path -AclObject $acl
    }
    catch {
        Write-Warning "Could not restrict ACL on $Path : $($_.Exception.Message)"
    }
}

function Invoke-Worker {
    param(
        [Parameter(Mandatory)][string]$Endpoint,
        [Parameter(Mandatory)][hashtable]$Body
    )
    $uri  = "$WorkerUrl$Endpoint"
    $json = $Body | ConvertTo-Json -Compress

    try {
        return Invoke-RestMethod -Uri $uri `
            -Method Post `
            -ContentType 'application/json' `
            -Body $json `
            -TimeoutSec 10
    }
    catch [System.Net.WebException] {
        # HTTP-level errors return a body we want to surface; transport errors
        # bubble up as a network failure.
        $response = $_.Exception.Response
        if ($null -ne $response) {
            $stream = $response.GetResponseStream()
            $reader = New-Object System.IO.StreamReader($stream)
            try {
                $bodyText = $reader.ReadToEnd()
                if ($bodyText) {
                    try { return $bodyText | ConvertFrom-Json } catch { }
                }
            }
            finally { $reader.Dispose() }
        }
        return [pscustomobject]@{ networkError = $true }
    }
    catch {
        return [pscustomobject]@{ networkError = $true }
    }
}

# ── main ──────────────────────────────────────────────────────────────────────

$Key = $Key.Trim()

if ($Key -cnotmatch $KeyPattern) {
    Write-Error "Invalid key format: `"$Key`"`nKeys must be in the format ARTH-XXXX-XXXX-XXXX-XXXX (uppercase letters and digits)."
    exit 1
}

$machineId = Get-MachineId
$result    = Invoke-Worker -Endpoint '/activate' -Body @{ key = $Key; machine_id = $machineId }

if ($result.PSObject.Properties.Match('networkError').Count -gt 0 -and $result.networkError) {
    Write-Error "Activation failed: License server unavailable.`nCheck your internet connection and try again."
    exit 1
}

if (-not $result.valid) {
    $reason = if ($result.PSObject.Properties.Match('reason').Count -gt 0 -and $result.reason -eq 'revoked') {
        'This license key has been revoked.'
    } else {
        'Invalid license key. Check your key or get one at productive@getarth.ai'
    }
    Write-Error "Activation failed: $reason"
    exit 1
}

New-Item -ItemType Directory -Path $ArthAIDir -Force | Out-Null

# Write the key (trailing newline matches the Node CLI's on-disk format).
# WriteAllText with UTF8-no-BOM produces a byte-identical file to fs.writeFileSync.
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($LicenseFile, "$Key`n", $utf8NoBom)
Set-UserOnlyAcl -Path $LicenseFile

# Validation cache so the first install/validate doesn't re-hit the network.
$unixTime = [int][Math]::Floor(([DateTimeOffset]::UtcNow).ToUnixTimeSeconds())
$cache = [ordered]@{
    key_hash  = Get-Sha256Hex -Text $Key
    valid     = $true
    timestamp = $unixTime
}
[System.IO.File]::WriteAllText($CacheFile, (($cache | ConvertTo-Json -Compress) + "`n"), $utf8NoBom)
Set-UserOnlyAcl -Path $CacheFile

Write-Host "License activated (org: $($result.org), tier: $($result.tier))"
Write-Host "Key stored at: $LicenseFile"
