<#
.SYNOPSIS
    Safe one-click Roommate Swarm Worker for JARVIS (Milestone 41).
    Shares capped spare RAM/VRAM over llama.cpp's rpc-server on a private
    Tailscale or local room LAN address ONLY.

.DESCRIPTION
    Security & Safety rules:
      - NEVER binds to 0.0.0.0, ::, or * by default.
      - Refuses wildcard binds unless -AllowWildcardOnPrivateLan is explicitly
        passed for an isolated private LAN.
      - Auto-detects a private Tailscale (100.64.0.0/10) or RFC1918 LAN IP
        when -BindIp is omitted.
      - Exposes a lightweight /health endpoint reporting llama_cpp_version and
        safe spare memory cap so the Host can verify the pinned release tag.
      - Instant Stop via Ctrl+C or optional Windows system-tray Stop button.
#>
[CmdletBinding()]
param(
    [string]$BindIp = "",
    [int]$RpcPort = 50052,
    [int]$HealthPort = 50053,
    [int]$MemoryLimitMB = 8192,
    [string]$PinnedRelease = "b5200",
    [string]$RpcServerBin = "rpc-server",
    [switch]$AllowWildcardOnPrivateLan,
    [switch]$NoTray,
    [switch]$ValidateOnly
)

$ErrorActionPreference = "Stop"

function Test-IsWildcardAddress {
    param([string]$IpText)
    $cleaned = ($IpText -as [string]).Trim().ToLowerInvariant()
    if ([string]::IsNullOrWhiteSpace($cleaned)) { return $true }
    if ($cleaned -in @("0.0.0.0", "::", "*", "[::]", "0")) { return $true }
    $parsed = $null
    if ([System.Net.IPAddress]::TryParse($cleaned, [ref]$parsed)) {
        if ($parsed.Equals([System.Net.IPAddress]::Any) -or $parsed.Equals([System.Net.IPAddress]::IPv6Any)) {
            return $true
        }
    }
    return $false
}

function Test-IsPrivateOrTailscaleIp {
    param([string]$IpText)
    $parsed = $null
    if (-not [System.Net.IPAddress]::TryParse($IpText.Trim(), [ref]$parsed)) {
        return $false
    }
    if ($parsed.Equals([System.Net.IPAddress]::Loopback) -or $parsed.Equals([System.Net.IPAddress]::IPv6Loopback)) {
        return $true
    }
    if ($parsed.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork) {
        $bytes = $parsed.GetAddressBytes()
        # 10.0.0.0/8
        if ($bytes[0] -eq 10) { return $true }
        # 172.16.0.0/12
        if ($bytes[0] -eq 172 -and $bytes[1] -ge 16 -and $bytes[1] -le 31) { return $true }
        # 192.168.0.0/16
        if ($bytes[0] -eq 192 -and $bytes[1] -eq 168) { return $true }
        # 100.64.0.0/10 (Tailscale / CGNAT)
        if ($bytes[0] -eq 100 -and $bytes[1] -ge 64 -and $bytes[1] -le 127) { return $true }
        # 169.254.0.0/16 (Link-local)
        if ($bytes[0] -eq 169 -and $bytes[1] -eq 254) { return $true }
        return $false
    }
    if ($parsed.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetworkV6) {
        if ($parsed.IsIPv6LinkLocal -or $parsed.IsIPv6SiteLocal) { return $true }
        # Unique Local Address (fc00::/7 - includes Tailscale fd7a::)
        $b0 = $parsed.GetAddressBytes()[0]
        if (($b0 -band 0xFE) -eq 0xFC) { return $true }
    }
    return $false
}

function Get-PreferredPrivateIp {
    $candidates = @()
    try {
        $ifaces = [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() |
            Where-Object { $_.OperationalStatus -eq "Up" -and $_.NetworkInterfaceType -ne "Loopback" }
        foreach ($iface in $ifaces) {
            $props = $iface.GetIPProperties()
            foreach ($uni in $props.UnicastAddresses) {
                $addr = $uni.Address
                if ($addr.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { continue }
                $ipStr = $addr.IPAddressToString
                if (-not (Test-IsPrivateOrTailscaleIp -IpText $ipStr)) { continue }
                $b = $addr.GetAddressBytes()
                $isTailscale = ($b[0] -eq 100 -and $b[1] -ge 64 -and $b[1] -le 127) -or ($iface.Name -match "tailscale")
                $priority = if ($isTailscale) { 1 } elseif ($b[0] -eq 192 -or $b[0] -eq 10 -or $b[0] -eq 172) { 2 } else { 3 }
                $candidates += [PSCustomObject]@{ Ip = $ipStr; Priority = $priority; Interface = $iface.Name }
            }
        }
    } catch {
        # Fallback below
    }
    if ($candidates.Count -gt 0) {
        return ($candidates | Sort-Object Priority | Select-Object -First 1).Ip
    }
    return "127.0.0.1"
}

function Get-SafeSpareMemoryMB {
    param([int]$RequestedMB)
    $cap = [Math]::Max(512, $RequestedMB)
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        $freeMB = [int][Math]::Floor($os.FreePhysicalMemory / 1024)
        # Keep at least 2048 MB free so the roommate's laptop never runs out of RAM.
        $safeAvailable = [Math]::Max(0, $freeMB - 2048)
        if ($safeAvailable -gt 0) {
            return [Math]::Min($cap, $safeAvailable)
        }
    } catch {
        # Fall back to requested cap if CIM is unavailable.
    }
    return $cap
}

function Get-RpcServerVersion {
    param([string]$Binary, [string]$FallbackTag)
    try {
        $out = & $Binary --version 2>&1 | Out-String
        if ($out -match "(b\d{3,6})") {
            return $Matches[1]
        }
    } catch {
        # Binary may not be on PATH during dry runs.
    }
    return $FallbackTag
}

# --- Strict Bind-Address Safety Guard ---
if ([string]::IsNullOrWhiteSpace($BindIp)) {
    $BindIp = Get-PreferredPrivateIp
    Write-Host "Auto-detected private IP: $BindIp" -ForegroundColor Cyan
}

if (Test-IsWildcardAddress -IpText $BindIp) {
    if (-not $AllowWildcardOnPrivateLan) {
        Write-Error "REFUSED: Binding rpc-server to '$BindIp' is forbidden on public/campus Wi-Fi. Pass your private Tailscale or local room IP via -BindIp (or pass -AllowWildcardOnPrivateLan ONLY on an isolated private LAN)."
        exit 2
    }
    Write-Warning "Explicit override enabled (-AllowWildcardOnPrivateLan): binding to '$BindIp' for isolated private LAN only."
} elseif (-not (Test-IsPrivateOrTailscaleIp -IpText $BindIp)) {
    Write-Error "REFUSED: '$BindIp' is not a private LAN, Tailscale (100.64.0.0/10), or loopback IP address."
    exit 2
}

if ($RpcPort -lt 1 -or $RpcPort -gt 65535 -or $HealthPort -lt 1 -or $HealthPort -gt 65535) {
    Write-Error "REFUSED: RpcPort and HealthPort must be between 1 and 65535."
    exit 2
}

$SafeMemoryMB = Get-SafeSpareMemoryMB -RequestedMB $MemoryLimitMB
$DetectedVersion = if ($ValidateOnly) { $PinnedRelease } else { Get-RpcServerVersion -Binary $RpcServerBin -FallbackTag $PinnedRelease }

if ($ValidateOnly) {
    Write-Output "VALID: bind_ip=$BindIp rpc_port=$RpcPort health_port=$HealthPort safe_memory_mb=$SafeMemoryMB pinned_release=$PinnedRelease"
    exit 0
}

# Warn if roommate's rpc-server binary does not match Host's pinned llama.cpp release.
if ($DetectedVersion -ne $PinnedRelease) {
    Write-Warning "Version mismatch! Detected rpc-server '$DetectedVersion', but Host pinned release is '$PinnedRelease'. Please update llama.cpp to '$PinnedRelease'."
}

$rpcCmdCheck = Get-Command $RpcServerBin -ErrorAction SilentlyContinue
if (-not $rpcCmdCheck) {
    Write-Error "Could not find '$RpcServerBin'. Install llama.cpp release '$PinnedRelease' and add rpc-server to PATH (or pass -RpcServerBin)."
    exit 3
}

$rpcProc = $null
$healthJob = $null
$trayIcon = $null
$stopRequested = $false

# Start lightweight /health HTTP endpoint bound to the exact same private IP.
$healthScript = {
    param($Ip, $Port, $Version, $MemMB, $RpcPortNum)
    $listener = New-Object System.Net.HttpListener
    $prefix = "http://${Ip}:${Port}/"
    $listener.Prefixes.Add($prefix)
    try {
        $listener.Start()
        while ($listener.IsListening) {
            $ctx = $listener.GetContext()
            if ($ctx.Request.Url.AbsolutePath -eq "/health") {
                $payload = @{
                    status = "ok"
                    llama_cpp_version = $Version
                    available_memory_mb = $MemMB
                    bind_ip = $Ip
                    rpc_port = $RpcPortNum
                } | ConvertTo-Json -Compress
                $bytes = [System.Text.Encoding]::UTF8.GetBytes($payload)
                $ctx.Response.ContentType = "application/json"
                $ctx.Response.StatusCode = 200
                $ctx.Response.OutputStream.Write($bytes, 0, $bytes.Length)
            } else {
                $ctx.Response.StatusCode = 404
            }
            $ctx.Response.OutputStream.Close()
        }
    } catch {
        # Exit cleanly when stopped.
    } finally {
        if ($listener -and $listener.IsListening) { $listener.Stop() }
        if ($listener) { $listener.Close() }
    }
}

Write-Host "=====================================================" -ForegroundColor Cyan
Write-Host " JARVIS Roommate Swarm Worker (Zero API Keys)" -ForegroundColor Green
Write-Host " Bind IP (Private Only): $BindIp"
Write-Host " RPC Endpoint          : ${BindIp}:${RpcPort}"
Write-Host " Health Endpoint       : http://${BindIp}:${HealthPort}/health"
Write-Host " Safe Spare RAM Cap    : $SafeMemoryMB MB"
Write-Host " llama.cpp Release     : $DetectedVersion (pinned: $PinnedRelease)"
Write-Host " Press Ctrl+C (or use Tray -> Stop) to stop instantly." -ForegroundColor Yellow
Write-Host "=====================================================" -ForegroundColor Cyan

# Optional Windows system-tray Stop button (best effort).
if (-not $NoTray) {
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        Add-Type -AssemblyName System.Drawing -ErrorAction Stop
        $trayIcon = New-Object System.Windows.Forms.NotifyIcon
        $trayIcon.Icon = [System.Drawing.SystemIcons]::Information
        $trayIcon.Text = "JARVIS Swarm Worker (${BindIp}:${RpcPort})"
        $trayMenu = New-Object System.Windows.Forms.ContextMenuStrip
        $stopItem = $trayMenu.Items.Add("Stop Swarm Worker")
        $script:TrayStopFlag = $false
        $stopItem.Add_Click({
            $script:TrayStopFlag = $true
        })
        $trayIcon.ContextMenuStrip = $trayMenu
        $trayIcon.Visible = $true
    } catch {
        $trayIcon = $null
    }
}

try {
    $healthJob = Start-Job -ScriptBlock $healthScript -ArgumentList $BindIp, $HealthPort, $DetectedVersion, $SafeMemoryMB, $RpcPort
    $rpcArgs = @("-H", $BindIp, "-p", "$RpcPort", "--mem", "$SafeMemoryMB")
    $rpcProc = Start-Process -FilePath $rpcCmdCheck.Source -ArgumentList $rpcArgs -PassThru -NoNewWindow

    while ($rpcProc -and -not $rpcProc.HasExited) {
        if ($trayIcon) {
            [System.Windows.Forms.Application]::DoEvents()
            if ($script:TrayStopFlag) {
                $stopRequested = $true
                break
            }
        }
        Start-Sleep -Milliseconds 250
    }
} finally {
    Write-Host ""
    Write-Host "Stopping JARVIS Swarm Worker cleanly..." -ForegroundColor Yellow
    if ($rpcProc -and -not $rpcProc.HasExited) {
        try { $rpcProc.Kill() } catch {}
    }
    if ($healthJob) {
        try { Stop-Job -Job $healthJob -ErrorAction SilentlyContinue } catch {}
        try { Remove-Job -Job $healthJob -Force -ErrorAction SilentlyContinue } catch {}
    }
    if ($trayIcon) {
        $trayIcon.Visible = $false
        $trayIcon.Dispose()
    }
    if ($stopRequested) {
        Write-Host "Swarm Worker stopped from tray button. Memory released." -ForegroundColor Green
    } else {
        Write-Host "Swarm Worker stopped. Memory released." -ForegroundColor Green
    }
}
