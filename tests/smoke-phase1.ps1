#Requires -Version 7.0
param(
    [int]$ApiPort = 18081,
    [int]$DesktopPort = 16081
)

$ErrorActionPreference = 'Stop'
$project = 'biyoo-phase1-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$composeFile = Join-Path $PSScriptRoot '../docker-compose.yml'
$api = "http://127.0.0.1:$ApiPort"
$desktop = "http://127.0.0.1:$DesktopPort"
$path = '/workspace/bots/research/notes.txt'
$fixtureUrl = 'http://127.0.0.1:8765/'

function Assert-True([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

function Invoke-Compose {
    & docker compose -f $composeFile -p $project @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed: $args" }
}

function Post-Sandbox([string]$Route, [hashtable]$Body) {
    Invoke-RestMethod -Uri "$api/$Route" -Method Post -ContentType 'application/json' `
        -Body (ConvertTo-Json -InputObject $Body -Depth 6 -Compress) -TimeoutSec 20
}

function Browser([string]$Action, [hashtable]$Parameters = @{}) {
    Post-Sandbox 'browser/action' @{ action = $Action; args = $Parameters }
}

function Start-BrowserFixture {
    Invoke-Compose exec -d -T sandbox-dev python -m http.server --bind 127.0.0.1 `
        --directory /workspace/shared/smoke 8765
    $ready = Post-Sandbox 'shell/exec' @{
        command = 'curl -fsS --retry 5 --retry-connrefused --retry-delay 1 -o /dev/null http://127.0.0.1:8765/'
    }
    Assert-True ($ready.exit_code -eq 0) "Browser fixture failed to start: $($ready.stderr)"
}

function Assert-DesktopStream {
    $viewer = Invoke-WebRequest -Uri "$desktop/vnc.html" -TimeoutSec 10
    Assert-True ($viewer.Content -match 'noVNC') 'The noVNC page did not load.'
    $socket = [System.Net.WebSockets.ClientWebSocket]::new()
    $cancel = [System.Threading.CancellationTokenSource]::new([TimeSpan]::FromSeconds(10))
    try {
        $socket.Options.AddSubProtocol('binary')
        $null = $socket.ConnectAsync([uri]"ws://127.0.0.1:$DesktopPort/websockify", $cancel.Token).GetAwaiter().GetResult()
        $buffer = [byte[]]::new(12)
        $offset = 0
        while ($offset -lt $buffer.Length) {
            $segment = [ArraySegment[byte]]::new($buffer, $offset, $buffer.Length - $offset)
            $message = $socket.ReceiveAsync($segment, $cancel.Token).GetAwaiter().GetResult()
            Assert-True ($message.Count -gt 0) 'The VNC server closed before sending its protocol version.'
            $offset += $message.Count
        }
        $version = [Text.Encoding]::ASCII.GetString($buffer)
        Assert-True ($version -match '^RFB \d{3}\.\d{3}\n$') "Unexpected VNC handshake: $version"
    } finally {
        $socket.Dispose()
        $cancel.Dispose()
    }
}

$previousApiPort = $env:BIYOO_API_PORT
$previousDesktopPort = $env:BIYOO_DESKTOP_PORT
$env:BIYOO_API_PORT = $ApiPort
$env:BIYOO_DESKTOP_PORT = $DesktopPort
try {
    Invoke-Compose config --quiet
    try {
        Invoke-Compose up --build --detach --wait --wait-timeout 90 sandbox-dev

        $health = Invoke-RestMethod -Uri "$api/health" -TimeoutSec 10
        Assert-True ($health.status -eq 'ok') 'The daemon or browser is unhealthy.'
        Assert-DesktopStream
        Write-Host 'PASS: sandbox health and live VNC handshake'

        $written = Post-Sandbox 'files/write' @{ path = 'bots/research/notes.txt'; content = 'shared sandbox' }
        Assert-True ($written.path -eq $path) 'The file response did not identify the path written.'
        $read = Post-Sandbox 'files/read' @{ path = $path }
        Assert-True ($read.content -ceq 'shared sandbox') 'The file contents do not match.'

        $result = Post-Sandbox 'shell/exec' @{
            command = 'printf "%s|" "$PWD"; cat notes.txt; printf "stderr" >&2; exit 7'
            cwd = '/workspace/bots/research'
        }
        Assert-True ($result.exit_code -eq 7) 'The shell did not return the command exit code.'
        Assert-True ($result.stdout -ceq '/workspace/bots/research|shared sandbox') 'The shell output or working directory is wrong.'
        Assert-True ($result.stderr -ceq 'stderr') 'The shell did not capture stderr separately.'

        $timeout = Post-Sandbox 'shell/exec' @{ command = 'printf before; sleep 20'; timeout = 1 }
        Assert-True ($timeout.timed_out -and $timeout.exit_code -eq 124 -and $timeout.stdout -ceq 'before') 'Shell timeout did not preserve partial output.'
        $output = Post-Sandbox 'shell/exec' @{ command = "printf prefix; head -c 15000 /dev/zero | tr '\0' x; printf tail" }
        Assert-True ($output.stdout.Length -eq 10000 -and $output.stdout.EndsWith('tail')) 'Shell output did not retain the bounded tail.'

        $outside = Invoke-WebRequest -Uri "$api/files/read" -Method Post -ContentType 'application/json' `
            -Body '{"path":"/workspace/../etc/passwd"}' -SkipHttpErrorCheck -TimeoutSec 10
        Assert-True ($outside.StatusCode -eq 400) 'The file API accepted a path outside the workspace.'
        $link = Post-Sandbox 'shell/exec' @{ command = 'ln -s /etc/os-release /workspace/bots/research/outside' }
        Assert-True ($link.exit_code -eq 0) 'The symlink test fixture was not created.'
        $outside = Invoke-WebRequest -Uri "$api/files/read" -Method Post -ContentType 'application/json' `
            -Body '{"path":"bots/research/outside"}' -SkipHttpErrorCheck -TimeoutSec 10
        Assert-True ($outside.StatusCode -eq 400) 'The file API followed a symlink.'
        Write-Host 'PASS: shell, timeout, output cap, and workspace file API'

        $fixture = @'
<!doctype html><title>Biyoo smoke test</title>
<input id="value" aria-label="Cookie value" />
<button id="save">Save cookie</button><p id="seen"></p>
<script>
  function showCookie() { document.querySelector('#seen').textContent = document.cookie; }
  document.querySelector('#save').onclick = () => {
    document.cookie = 'biyoo=' + document.querySelector('#value').value + '; Max-Age=3600; Path=/';
    showCookie();
  };
  showCookie();
</script>
'@
        Post-Sandbox 'files/write' @{ path = 'shared/smoke/index.html'; content = $fixture } | Out-Null
        Start-BrowserFixture
        $page = Browser 'goto' @{ url = $fixtureUrl }
        Assert-True ($page.title -ceq 'Biyoo smoke test') 'Chromium did not reach the test page.'
        Browser 'type' @{ selector = '#value'; text = 'persisted' } | Out-Null
        Browser 'click' @{ selector = '#save' } | Out-Null
        $page = Browser 'extract_dom'
        Assert-True ($page.text -match 'biyoo=persisted') 'Chromium did not set the cookie.'
        $screenshot = Browser 'screenshot'
        $png = [Convert]::FromBase64String($screenshot.data)
        Assert-True ($screenshot.mime_type -eq 'image/png' -and $png.Length -gt 8 -and $png[0] -eq 137) 'Chromium did not return a PNG.'
        Write-Host 'PASS: browser navigation, typing, clicking, DOM extraction, and screenshot'

        Invoke-Compose restart sandbox-dev
        Invoke-Compose up --no-build --detach --wait --wait-timeout 90 sandbox-dev
        $read = Post-Sandbox 'files/read' @{ path = $path }
        Assert-True ($read.content -ceq 'shared sandbox') 'Workspace file was lost on restart.'
        Start-BrowserFixture
        Browser 'goto' @{ url = $fixtureUrl } | Out-Null
        $page = Browser 'extract_dom'
        Assert-True ($page.text -match 'biyoo=persisted') 'Chromium cookie was lost on restart.'
        Write-Host 'PASS: files and Chromium cookie survive a container restart'
    } catch {
        & docker compose -f $composeFile -p $project logs --tail 100 sandbox-dev
        throw
    } finally {
        & docker compose -f $composeFile -p $project down --volumes --rmi local
    }
} finally {
    $env:BIYOO_API_PORT = $previousApiPort
    $env:BIYOO_DESKTOP_PORT = $previousDesktopPort
}
