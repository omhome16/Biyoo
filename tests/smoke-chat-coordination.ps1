#Requires -Version 7.0
param([int]$Port = 38700, [string]$Project = 'biyoo-chat-proof', [switch]$LocalModel)

$ErrorActionPreference = 'Stop'
if ($Project -notmatch '^biyoo-chat-[a-z0-9-]+$') { throw 'Use a disposable chat test project.' }
$base = "http://127.0.0.1:$Port/api/v1"

function Api([string]$Path, [string]$Method = 'Get', $Body = $null, [int]$Status = 200) {
    $options = @{ Method = $Method; SkipHttpErrorCheck = $true; TimeoutSec = 15 }
    if ($null -ne $Body) {
        $options.ContentType = 'application/json'
        $options.Body = ConvertTo-Json -InputObject $Body -Depth 7 -Compress
    }
    $response = Invoke-WebRequest "$base/$Path" @options
    if ($response.StatusCode -ne $Status) { throw "$Method $Path returned $($response.StatusCode): $($response.Content)" }
    if ($response.Headers.'Content-Disposition') {
        if ($response.Content -is [byte[]]) { return [Text.Encoding]::UTF8.GetString($response.Content) }
        return [string]$response.Content
    }
    return $response.Content | ConvertFrom-Json
}

function Wait-For([scriptblock]$Check, [string]$Description, [int]$Seconds = 85) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    do {
        if ($found = &$Check) { return $found }
        Start-Sleep -Milliseconds 600
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $Description."
}

function Wait-Run([string]$RunId, [string]$Status = 'COMPLETED', [int]$Seconds = 85) {
    Wait-For {
        $run = Api "runs/$RunId"
        if ($run.status -in 'FAILED','INCOMPLETE') { throw "Run $($run.status): $($run.answer) $($run.error)" }
        if ($run.status -eq $Status) { $run }
    } "run $RunId to reach $Status" $Seconds
}

function Checkpoint-Count([guid]$RunId) {
    $sql = "SELECT (SELECT count(*) FROM checkpoints WHERE thread_id = '$RunId') + (SELECT count(*) FROM checkpoint_writes WHERE thread_id = '$RunId') + (SELECT count(*) FROM checkpoint_blobs WHERE thread_id = '$RunId');"
    $value = docker compose -p $Project exec -T postgres psql -X -U biyoo -d biyoo -Atc $sql
    if ($LASTEXITCODE) { throw 'Could not read the disposable checkpoint database.' }
    return [int]$value
}

$demo = Api 'bots' Post @{ name = 'Chat deletion approval fixture' } 201
$demoPath = "bots/$($demo.id)"
$pending = Api "$demoPath/messages" Post @{ content = 'Run a mock external send tool.' } 202
$waiting = Wait-Run $pending.run_id 'WAITING_APPROVAL'
$null = Api "$demoPath/messages" Delete $null 409
$null = Api "approvals/$($waiting.approval_id)/resolve" Post @{ decision = 'REJECTED' } 202
$null = Wait-Run $pending.run_id
Write-Host 'PASS: chat deletion is blocked while a run awaits approval'

$team = Api 'teams' Post @{ name = 'Chat deletion artifact fixture' } 201
$chat = "bots/$($team.coordinator.id)"
$root = Api "$chat/messages" Post @{ content = 'Count workspace entries and write a workspace report.' } 202
$null = Wait-Run $root.run_id
$before = @(Api "$chat/artifacts")
$beforeMessages = @(Api "$chat/messages")
$beforeWork = @(Api "teams/$($team.coordinator.id)/work")
if ($before.Count -lt 2 -or $beforeMessages.Count -lt 2 -or $beforeWork.Count -ne 2) {
    throw 'The deletion fixture did not create a chat, shared outputs, and two specialist jobs.'
}
if ((Checkpoint-Count $root.run_id) -le 0) { throw 'The test did not create a saved graph context.' }

$deleted = Api "$chat/messages" Delete
if ($deleted.deleted_messages -ne $beforeMessages.Count -or -not $deleted.event_id) {
    throw 'Delete did not confirm the expected number of messages.'
}
if (@(Api "$chat/messages").Count -or @(Api "teams/$($team.coordinator.id)/work").Count) {
    throw 'The deleted conversation or handoffs are still visible in the coordinator chat.'
}
$null = Api "runs/$($root.run_id)" Get $null 404
if ((Checkpoint-Count $root.run_id) -ne 0) { throw 'Deleted run context still exists.' }
$after = @(Api "$chat/artifacts")
if ($after.Count -ne $before.Count) { throw 'Deleting the chat removed saved artifacts.' }
$null = Api "$chat/artifacts/$($after[0].id)"
if (-not @(Api "$demoPath/messages").Count) { throw 'Deleting one chat changed a different bot.' }
Write-Host 'PASS: removed one chat and its graph context, preserved separate chats and artifact downloads'

$fresh = Api "$chat/messages" Post @{ content = 'hello' } 202
$freshReply = Wait-Run $fresh.run_id
if ($freshReply.answer -notmatch 'Hello' -or @(Api "$chat/messages").Count -ne 2) {
    throw 'The coordinator did not start a fresh conversation.'
}
Write-Host 'PASS: the coordinator starts a fresh chat after deletion'

if ($LocalModel) {
    $local = Api 'teams' Post @{ name = 'Named assignment fixture'; model_provider = 'local' } 201
    $localChat = "bots/$($local.coordinator.id)"
    $null = Api "bots/$($local.writer.id)/messages" Post @{ content = 'Invalid routing test'; assignee = 'researcher' } 422
    $direct = Api "$localChat/messages" Post @{
        assignee = 'writer'
        content = 'Write a brief Markdown checklist with two concrete steps for handing over a desk. Save it as handover.md.'
    } 202
    $run = Wait-Run $direct.run_id 'COMPLETED' 140
    $handoffs = @(Api "runs/$($run.id)/handoffs")
    if ($handoffs.Count -ne 1 -or $handoffs[0].specialist_id -ne $local.writer.id -or
        -not $handoffs[0].artifact_id -or $run.answer -notmatch 'Writer finished') {
        throw "Direct writer assignment did not finish as one handoff. $($run.answer)"
    }
    $null = Api "$localChat/artifacts/$($handoffs[0].artifact_id)"
    Write-Host 'PASS: direct writer assignment completed with one specialist and a downloadable result'

    $browse = Api "$localChat/messages" Post @{
        assignee = 'researcher'
        content = 'Use browser_goto to open http://127.0.0.1:8080/health in the computer. Inspect it and save a short Markdown note with the health value.'
    } 202
    $work = Wait-For {
        Api "teams/$($local.coordinator.id)/work" | Where-Object approval_id | Select-Object -First 1
    } 'a direct researcher approval' 130
    if ($work.specialist_id -ne $local.researcher.id) { throw 'The research approval is assigned to the wrong specialist.' }
    $null = Api "$localChat/messages" Delete $null 409
    $approval = Api "approvals/$($work.approval_id)"
    if ($approval.tool_name -ne 'browser_goto') { throw 'Unexpected approval in the research test.' }
    $null = Api "approvals/$($approval.id)/resolve" Post @{ decision = 'APPROVED' } 202
    $finished = Wait-Run $browse.run_id 'COMPLETED' 140
    $research = @(Api "runs/$($finished.id)/handoffs")
    if ($research.Count -ne 1 -or $research[0].state -ne 'COMPLETED') {
        throw "Direct researcher assignment did not finish. $($finished.answer)"
    }
    Write-Host 'PASS: team work exposed the researcher approval and the same assignment resumed'
}
