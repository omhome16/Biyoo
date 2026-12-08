#Requires -Version 7.0
param([int]$Port = 33000, [int]$ControlPort = 38000, [int]$ApiPort = 38081, [int]$DesktopPort = 36081)

$ErrorActionPreference = 'Stop'
$project = 'biyoo-phase3-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$composeFile = Join-Path $PSScriptRoot '../docker-compose.yml'
$base = "http://127.0.0.1:$Port/api/v1"
$variables = @{ BIYOO_WORKSPACE_PORT = $Port; BIYOO_CONTROL_PORT = $ControlPort; BIYOO_API_PORT = $ApiPort; BIYOO_DESKTOP_PORT = $DesktopPort }
$previous = @{}

function Compose {
    docker compose -p $project -f $composeFile @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed: $args" }
}

function Post([string]$Route, [hashtable]$Body, [int]$Status = 200) {
    $response = Invoke-WebRequest "$base/$Route" -Method Post -ContentType 'application/json' -SkipHttpErrorCheck `
        -TimeoutSec 30 -Body (ConvertTo-Json -InputObject $Body -Depth 6 -Compress)
    if ($response.StatusCode -ne $Status) { throw "$Route returned $($response.StatusCode): $($response.Content)" }
    $response.Content | ConvertFrom-Json
}

function Wait-For([scriptblock]$Check, [string]$What) {
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    do {
        if ($result = & $Check) { return $result }
        Start-Sleep -Milliseconds 300
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $What."
}

foreach ($name in $variables.Keys) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $variables[$name].ToString(), 'Process')
}
try {
    Compose config --quiet frontend
    try {
        Compose up --build --detach --wait --wait-timeout 120 frontend
        $page = Invoke-WebRequest "http://127.0.0.1:$Port/" -TimeoutSec 10
        if ($page.Content -notmatch 'Biyoo') { throw 'The workspace UI did not load.' }
        $bot = Post 'bots' @{ name = 'Desktop tester' } 201
        $other = Post 'bots' @{ name = 'Second bot' } 201
        $desktop = "bots/$($bot.id)/computer"
        $lease = Post "$desktop/takeover" @{}
        $null = Post "bots/$($other.id)/computer/takeover" @{} 409
        $null = Post "$desktop/renew" @{ token = $lease.token }
        foreach ($app in @('files', 'terminal', 'browser')) {
            $result = Post "$desktop/apps/$app" @{ token = $lease.token }
            if ($result.app -ne $app) { throw "The sandbox did not open $app." }
        }
        $null = Wait-For {
            $titles = Compose exec -T sandbox-dev wmctrl -lx | Out-String
            $titles -match '\bxterm\.XTerm\b' -and $titles -match '\bpcmanfm\.Pcmanfm\b'
        } 'live file-manager and terminal windows'
        Write-Host 'PASS: the shared desktop grants one owner and starts Linux apps'

        $editor = (Compose exec -T sandbox-dev xdg-mime query default text/plain | Out-String).Trim()
        if ($editor -ne 'org.xfce.mousepad.desktop') { throw "Plain text has the wrong default application: $editor" }
        $filePath = "/workspace/bots/$($bot.id)/hello.txt"
        $fixture = @{ path = $filePath; content = 'Check the text editor association.' } | ConvertTo-Json -Compress
        $null = Invoke-RestMethod "http://127.0.0.1:$ApiPort/files/write" -Method Post `
            -ContentType 'application/json' -Body $fixture -TimeoutSec 8
        Compose exec -d -T sandbox-dev xdg-open $filePath
        $null = Wait-For {
            (Compose exec -T sandbox-dev wmctrl -lx | Out-String) -match '(?im)^.*mousepad.*hello\.txt'
        } 'hello.txt to open in Mousepad from the desktop association'
        Write-Host 'PASS: hello.txt opens in the default Linux text editor'
        $wallpaper = Compose exec -T sandbox-dev xprop -root _XROOTPMAP_ID | Out-String
        if ($wallpaper -notmatch 'PIXMAP.*0x[0-9a-f]+') { throw 'The wallpaper was not applied to the X display.' }
        $terminal = Compose exec -T sandbox-dev xrdb -query | Out-String
        if ($terminal -notmatch 'XTerm\*background:\s+#251f32') { throw 'The terminal theme was not applied.' }
        Write-Host 'PASS: the live X display has its wallpaper and terminal theme'

        $run = Post "bots/$($bot.id)/messages" @{ content = 'Open http://127.0.0.1:8080/health in the browser.' } 202
        $runUrl = "$base/runs/$($run.run_id)"
        $waiting = Wait-For { $entry = Invoke-RestMethod $runUrl; if ($entry.status -eq 'WAITING_APPROVAL') { $entry } } 'browser tool approval'
        $null = Post "approvals/$($waiting.approval_id)/resolve" @{ decision = 'APPROVED' } 202
        $null = Wait-For { ((Invoke-RestMethod "$base/bots") | Where-Object id -eq $bot.id).status -eq 'BLOCKED' } 'the approved browser action to wait for handback'
        $null = Post "$desktop/release" @{ token = $lease.token }
        $null = Wait-For { (Invoke-RestMethod $runUrl).status -eq 'COMPLETED' } 'the run to resume after handback'
        $tools = (Invoke-RestMethod "$runUrl/tools").tools
        if ($tools.Count -ne 1 -or $tools[0].result.url -ne 'http://127.0.0.1:8080/health') { throw 'The browser did not resume exactly one recorded action.' }
        Write-Host 'PASS: an approved browser action waits during takeover and resumes on handback'

        $job = Post "bots/$($bot.id)/messages" @{ content = 'Run the shell command: printf phase-three' } 202
        $runUrl = "$base/runs/$($job.run_id)"
        $waiting = Wait-For { $entry = Invoke-RestMethod $runUrl; if ($entry.status -eq 'WAITING_APPROVAL') { $entry } } 'shell approval'
        $null = Post "approvals/$($waiting.approval_id)/resolve" @{ decision = 'APPROVED' } 202
        $null = Wait-For { (Invoke-RestMethod $runUrl).status -eq 'COMPLETED' } 'the shell run'
        $tools = (Invoke-RestMethod "$runUrl/tools").tools
        if ($tools[0].result.stdout -cne 'phase-three' -or $tools[0].result.exit_code -ne 0) { throw 'The shell result did not match the command.' }
        Write-Host 'PASS: shell output is available through the workspace API'
    } catch {
        docker compose -p $project -f $composeFile logs --tail 90 frontend control sandbox-dev
        throw
    } finally {
        docker compose -p $project -f $composeFile down --volumes --rmi local
    }
} finally {
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process') }
}
