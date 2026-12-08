#Requires -Version 7.0
param([int]$Port = 33400, [int]$ControlPort = 38400, [int]$ApiPort = 38481,
    [int]$DesktopPort = 36481, [switch]$LocalModel, [switch]$GitHub, [switch]$UseRunningStack)

$ErrorActionPreference = 'Stop'
$project = 'biyoo-phase4-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$composeFile = Join-Path $PSScriptRoot '../docker-compose.yml'
$base = "http://127.0.0.1:$Port/api/v1"
$variables = @{ BIYOO_WORKSPACE_PORT = $Port; BIYOO_CONTROL_PORT = $ControlPort; BIYOO_API_PORT = $ApiPort; BIYOO_DESKTOP_PORT = $DesktopPort }
$previous = @{}

function Compose {
    docker compose -p $project -f $composeFile @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed: $args" }
}

function Request([string]$Route, [string]$Method = 'Get', $Body = $null, [int]$Status = 200, [hashtable]$Headers = @{}) {
    $options = @{ Method = $Method; SkipHttpErrorCheck = $true; Headers = $Headers; TimeoutSec = 12 }
    if ($null -ne $Body) {
        $options.ContentType = 'application/json'
        $options.Body = if ($Body -is [string]) { $Body } else { ConvertTo-Json -InputObject $Body -Depth 8 -Compress }
    }
    $response = Invoke-WebRequest "$base/$Route" @options
    if ($response.StatusCode -ne $Status) { throw "$Method $Route returned $($response.StatusCode); expected $Status." }
    if ($response.Headers.'Content-Disposition') { return $response }
    return $response.Content | ConvertFrom-Json
}

function Wait-For([scriptblock]$Check, [string]$What, [int]$Seconds = 30) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    do {
        if ($result = & $Check) { return $result }
        Start-Sleep -Milliseconds 750
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $What."
}

function Wait-Run([string]$Id, [string]$Status = 'COMPLETED') {
    Wait-For {
        $run = Request "runs/$Id"
        if ($run.status -eq 'FAILED') { throw "Run failed: $($run.error)" }
        if ($run.status -eq $Status) { $run }
    } "run $Id to reach $Status" 130
}

function Artifact([string]$BotId, [string]$RunId, [string]$Title) {
    $tools = (Request "runs/$RunId/tools").tools
    $saved = @($tools | Where-Object { $_.tool_name -eq 'save_artifact' -and $_.status -eq 'COMPLETED' })
    if ($saved.Count -ne 1) { throw 'Expected exactly one completed artifact write.' }
    $file = Request "bots/$BotId/artifacts/$($saved[0].result.artifact_id)"
    $content = if ($file.Content -is [byte[]]) { [Text.Encoding]::UTF8.GetString($file.Content) } else { [string]$file.Content }
    if ($content -notmatch $Title) { throw 'Downloaded report has unexpected contents.' }
    return $content
}

foreach ($name in $variables.Keys) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $variables[$name].ToString(), 'Process')
}
try {
    if (-not $UseRunningStack) { Compose up --build --detach --wait --wait-timeout 160 frontend scheduler }

    $demo = Request 'bots' Post @{ name = 'Phase 4 schedule proof' } 201
    $path = "bots/$($demo.id)"
    $routine = Request "$path/routines" Post @{
        name = 'Timed workspace check-in'; prompt = 'Check my workspace'; skill = 'workspace-report'
        trigger = 'cron'; cron = '* * * * *'; timezone = 'Asia/Kolkata'
    } 201
    $answer = Wait-For {
        Request "$path/messages" | Where-Object { $_.role -eq 'assistant' } | Select-Object -First 1
    } 'the scheduled check-in with all browser tabs closed' 95
    $null = Artifact $demo.id $answer.run_id '# Workspace report'
    $null = Request "$path/routines/$($routine.id)" Patch @{ enabled = $false }
    Write-Host 'PASS: cron and MCP produced a downloadable report from a background routine'

    $hookBot = Request 'bots' Post @{ name = 'Phase 4 webhook proof' } 201
    $hookPath = "bots/$($hookBot.id)"
    $hook = Request "$hookPath/routines" Post @{
        name = 'Approval check'; prompt = 'Run a mock external send tool.'; trigger = 'webhook'
    } 201
    $raw = '{"kind":"test"}'
    $delivery = 'delivery-one'
    $signer = [System.Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes($hook.webhook_secret))
    try {
        $signature = 'sha256=' + [Convert]::ToHexString($signer.ComputeHash([Text.Encoding]::UTF8.GetBytes("$delivery.$raw"))).ToLowerInvariant()
    } finally { $signer.Dispose() }
    $hookRoute = "webhooks/$($hook.id)"
    $headers = @{ 'X-Biyoo-Delivery' = $delivery; 'X-Biyoo-Signature' = $signature }
    $null = Request $hookRoute Post '{"kind":"tampered"}' 401 $headers
    $first = Request $hookRoute Post $raw 202 $headers
    $again = Request $hookRoute Post $raw 202 $headers
    if ($first.id -ne $again.id) { throw 'Webhook retry inserted a second trigger.' }
    $accepted = Wait-For { $item = Request $hookRoute Post $raw 202 $headers; if ($item.run_id) { $item } } 'the webhook run'
    $waiting = Wait-Run $accepted.run_id 'WAITING_APPROVAL'
    if ((Request "runs/$($waiting.id)/tools").tools.Count -ne 0) { throw 'Approval was bypassed.' }
    $null = Request "approvals/$($waiting.approval_id)/resolve" Post @{ decision = 'REJECTED' } 202
    $null = Wait-Run $waiting.id
    Write-Host 'PASS: webhook signing, idempotency, and the existing approval gate'

    if ($GitHub) {
        $submitted = Request "$path/messages" Post @{
            content = 'Read the open issues in microsoft/playwright and save a short report.'
            skill = 'github-issues'
        } 202
        $githubRun = Wait-Run $submitted.run_id
        $null = Artifact $demo.id $githubRun.id 'microsoft/playwright'
        Write-Host 'PASS: public GitHub data was read through the local MCP server'
    }

    if ($LocalModel) {
        $bot = Request 'bots' Post @{ name = 'Phase 4 local model proof'; model_provider = 'local' } 201
        $botPath = "bots/$($bot.id)"
        $submitted = Request "$botPath/messages" Post @{
            content = 'Check my workspace using the prescribed MCP tool and save a short Markdown report.'
            skill = 'workspace-report'
        } 202
        $report = Wait-Run $submitted.run_id
        $null = Artifact $bot.id $report.id '(?i)workspace'
        $toolNames = (Request "runs/$($report.id)/tools").tools | Where-Object status -EQ 'COMPLETED' | Select-Object -ExpandProperty tool_name
        if ('mcp_workspace_status' -notin $toolNames) { throw 'Local Qwen did not complete an MCP call.' }

        $saved = Request "$botPath/messages" Post @{
            content = 'Use the save_memory tool now with content exactly "I prefer chamomile tea before bedtime." and source_tag exactly "phase4_test".'
        } 202
        $null = Wait-Run $saved.run_id
        $tag = Request "$botPath/memory-tags" | Where-Object source_tag -eq 'phase4_test'
        if (-not $tag) { throw 'Local Qwen did not save a searchable memory.' }
        $found = Request "$botPath/messages" Post @{
            content = 'Call search_memory now with query "preferred drink before sleep". Answer only after the tool responds.'
        } 202
        $null = Wait-Run $found.run_id
        $memorySearch = (Request "runs/$($found.run_id)/tools").tools | Where-Object tool_name -eq 'search_memory'
        if ('phase4_test' -notin $memorySearch.result.matches.source_tag) { throw 'Semantic search did not retrieve the saved memory.' }
        $removed = Request "$botPath/memory-tags/phase4_test" Delete
        if ($removed.deleted -lt 1 -or (Request "$botPath/memory-tags" | Where-Object source_tag -eq 'phase4_test')) {
            throw 'The source-tag deletion did not remove the test memory.'
        }
        Write-Host 'PASS: local Qwen used MCP, saved a report, stored and searched memory, and memory deletion removed the tag'
    }
} finally {
    if (-not $UseRunningStack) { Compose down --volumes --rmi local }
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
}
