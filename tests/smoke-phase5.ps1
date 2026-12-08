#Requires -Version 7.0
param([int]$Port = 33500, [int]$ControlPort = 38500, [int]$ApiPort = 38581, [int]$DesktopPort = 36581,
    [switch]$LocalModel, [switch]$LocalTeam, [string]$TestProject = '')

$ErrorActionPreference = 'Stop'
$reuse = [bool]$TestProject
if ($reuse -and $TestProject -notmatch '^biyoo-phase5-[a-z0-9-]+$') { throw 'Use a dedicated Phase 5 test project.' }
$project = if ($reuse) { $TestProject } else { 'biyoo-phase5-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8) }
$composeFile = Join-Path $PSScriptRoot '../docker-compose.yml'
$base = "http://127.0.0.1:$Port/api/v1"
$sandbox = "http://127.0.0.1:$ApiPort"
$variables = @{ BIYOO_WORKSPACE_PORT = $Port; BIYOO_CONTROL_PORT = $ControlPort; BIYOO_API_PORT = $ApiPort; BIYOO_DESKTOP_PORT = $DesktopPort }
$previous = @{}
$formUrl = 'http://127.0.0.1:8787/browser-form.html'

function Compose {
    docker compose -p $project -f $composeFile @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed: $args" }
}

function Request([string]$Route, [string]$Method = 'Get', $Body = $null, [int]$Status = 200) {
    $options = @{ Method = $Method; SkipHttpErrorCheck = $true; TimeoutSec = 12 }
    if ($null -ne $Body) {
        $options.ContentType = 'application/json'
        $options.Body = ConvertTo-Json -InputObject $Body -Depth 8 -Compress
    }
    $response = Invoke-WebRequest "$base/$Route" @options
    if ($response.StatusCode -ne $Status) { throw "$Method $Route returned $($response.StatusCode); expected $Status." }
    if ($response.Headers.'Content-Disposition') {
        if ($response.Content -is [byte[]]) { return [Text.Encoding]::UTF8.GetString($response.Content) }
        return [string]$response.Content
    }
    return $response.Content | ConvertFrom-Json
}

function BrowserAction([string]$Action, [hashtable]$Arguments) {
    $body = ConvertTo-Json @{ action = $Action; args = $Arguments } -Depth 6 -Compress
    Invoke-RestMethod "$sandbox/browser/action" -Method Post -ContentType 'application/json' -TimeoutSec 15 -Body $body
}

function Wait-For([scriptblock]$Check, [string]$What, [int]$Seconds = 120) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    do {
        if ($result = & $Check) { return $result }
        Start-Sleep -Milliseconds 800
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $What."
}

function Wait-Run([string]$RunId, [string]$Status = 'COMPLETED') {
    Wait-For {
        $run = Request "runs/$RunId"
        if ($run.status -eq 'FAILED') { throw "Run failed: $($run.error)" }
        if ($run.status -eq $Status) { $run }
        elseif ($run.status -eq 'COMPLETED') { throw "Run ended before $Status. $($run.answer)" }
    } "run $RunId to reach $Status" 180
}

function Test-TeamReport($Team, [string]$RunId, [string]$ExpectedText) {
    $run = Wait-Run $RunId
    $handoffs = @(Request "runs/$RunId/handoffs")
    if ($handoffs.Count -ne 2 -or $handoffs[0].specialist_id -ne $Team.researcher.id -or
        $handoffs[1].specialist_id -ne $Team.writer.id) {
        throw "Expected a researcher then a writer. Coordinator answer: $($run.answer)"
    }
    if (@($handoffs | Where-Object state -NE 'COMPLETED').Count) {
        throw "Handoff failed. $($handoffs.summary -join ' ')"
    }
    $writer = $handoffs[1]
    if ($writer.input_ids -notcontains $handoffs[0].id) { throw 'The writer did not receive the research handoff ID.' }
    if (-not $writer.path.StartsWith("/workspace/shared/$($writer.id)/")) { throw 'The report was not saved in its handoff directory.' }
    $writerTools = (Request "runs/$($writer.child_run_id)/tools").tools
    if ('read_handoff' -notin $writerTools.tool_name) { throw 'The writer did not read its assigned evidence.' }
    $content = Request "bots/$($Team.coordinator.id)/artifacts/$($writer.artifact_id)"
    if ($content -notmatch $ExpectedText) { throw 'The downloadable report did not contain the expected research.' }
    $null = Request "bots/$($Team.researcher.id)/artifacts/$($writer.artifact_id)" Get $null 404
}

foreach ($name in $variables.Keys) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $variables[$name].ToString(), 'Process')
}
try {
    if (-not $reuse) { Compose up --build --detach --wait --wait-timeout 160 frontend scheduler }
    $fixture = Join-Path $PSScriptRoot 'fixtures/browser-form.html'
    Compose exec -T sandbox-dev mkdir -p /tmp/biyoo-phase5-form
    Compose cp $fixture 'sandbox-dev:/tmp/biyoo-phase5-form/browser-form.html'
    Compose exec -d sandbox-dev /opt/biyoo-venv/bin/python -m http.server 8787 --bind 127.0.0.1 --directory /tmp/biyoo-phase5-form

    $scope = [guid]::NewGuid().ToString()
    $null = BrowserAction goto @{ url = $formUrl }
    $snapshot = BrowserAction inspect_page @{ run_id = $scope }
    if ('Full name' -notin $snapshot.fields.label -or 'Submit sample' -notin $snapshot.controls.label) { throw 'The form controls were not exposed.' }
    $anotherRun = BrowserAction fill_field @{ run_id = [guid]::NewGuid().ToString(); page_url = $formUrl; label = 'Full name'; text = 'Wrong run' }
    if ($anotherRun.ok -ne $false) { throw 'A different run used an inspection that it did not own.' }
    $null = BrowserAction goto @{ url = $formUrl }
    $stale = BrowserAction fill_field @{ run_id = $scope; page_url = $formUrl; label = 'Full name'; text = 'Stale test' }
    if ($stale.ok -ne $false) { throw 'A stale inspection permitted a form change.' }
    Write-Host 'PASS: Playwright exposes form labels and rejects stale or cross-run edits'

    if ($LocalModel) {
        $bot = Request 'bots' Post @{ name = 'Qwen form proof'; model_provider = 'local' } 201
        $run = Request "bots/$($bot.id)/messages" Post @{
            skill = 'browser-form'
            content = "Open $formUrl. Inspect the form. Use browser_fill for Full name with Riley Test and then use browser_click separately on Submit sample. Inspect the confirmation afterward."
        } 202
        foreach ($needed in 'browser_goto', 'browser_fill', 'browser_click') {
            $waiting = Wait-Run $run.run_id 'WAITING_APPROVAL'
            $approval = Request "approvals/$($waiting.approval_id)"
            if ($approval.tool_name -ne $needed) { throw "Expected $needed approval, got $($approval.tool_name)." }
            $null = Request "approvals/$($approval.id)/resolve" Post @{ decision = 'APPROVED' } 202
            $null = Wait-For { $row = Request "runs/$($run.run_id)"; if ($row.status -ne 'WAITING_APPROVAL' -or $row.approval_id -ne $approval.id) { $row } } 'the current approval to resume'
        }
        $null = Wait-Run $run.run_id
        $tools = (Request "runs/$($run.run_id)/tools").tools
        $fill = $tools | Where-Object tool_name -EQ browser_fill | Select-Object -First 1
        if ($fill.result.verified -ne $true) { throw 'Qwen did not verify the field value.' }
        $observed = BrowserAction extract_dom @{}
        if ($observed.text -notmatch 'Sample received for Riley Test') { throw 'The approved form was not submitted.' }
        Write-Host 'PASS: real local Qwen inspected, filled, verified, and submitted the sample form through the approval gate'
    }

    $demo = Request 'teams' Post @{ name = 'Phase 5 demo team' } 201
    $coordinator = $demo.coordinator.id
    $parent = Request "bots/$coordinator/messages" Post @{ content = "Research $formUrl and write a short team report." } 202
    $null = Wait-Run $parent.run_id 'WAITING_HANDOFF'
    $research = Wait-For {
        Request "runs/$($parent.run_id)/handoffs" | Where-Object child_run_id | Select-Object -First 1
    } 'a specialist run to be created'
    $waiting = Wait-Run $research.child_run_id 'WAITING_APPROVAL'
    if ((Request "runs/$($waiting.id)/tools").tools.Count) { throw 'The specialist browser action ran before approval.' }
    $null = Request "bots/$coordinator/messages" Post @{ content = 'Start a concurrent run' } 409
    $null = Request "approvals/$($waiting.approval_id)/resolve" Post @{ decision = 'APPROVED' } 202
    Test-TeamReport $demo $parent.run_id 'Biyoo sample form'
    Write-Host 'PASS: the coordinator waited for its specialist, passed evidence to the writer, and published the report'

    if ($LocalTeam) {
        $team = Request 'teams' Post @{ name = 'Phase 5 Qwen team'; model_provider = 'local' } 201
        $run = Request "bots/$($team.coordinator.id)/messages" Post @{
            content = 'Delegate to the researcher to count workspace entries, then pass that handoff to the writer. Ask the writer to use read_handoff and save a short workspace report.'
        } 202
        Test-TeamReport $team $run.run_id 'shared|workspace'
        Write-Host 'PASS: the local Qwen team completed both specialist handoffs and delivered a downloadable report'
    }
} finally {
    if (-not $reuse) { Compose down --volumes --rmi local }
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
}
