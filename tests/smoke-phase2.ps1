#Requires -Version 7.0
param([int]$Port = 28000, [int]$SandboxPort = 28081, [int]$DesktopPort = 26081)

$ErrorActionPreference = 'Stop'
$project = 'biyoo-phase2-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$compose = Join-Path $PSScriptRoot '../docker-compose.yml'
$base = "http://127.0.0.1:$Port/api/v1"
$sandbox = "http://127.0.0.1:$SandboxPort"
$variables = @{ BIYOO_CONTROL_PORT = $Port; BIYOO_API_PORT = $SandboxPort; BIYOO_DESKTOP_PORT = $DesktopPort }
$previous = @{}

function Assert-True([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

function Compose {
    docker compose -f $compose -p $project @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose failed: $args" }
}

function Post([string]$Url, [hashtable]$Body) {
    Invoke-RestMethod $Url -Method Post -ContentType 'application/json' -TimeoutSec 10 `
        -Body (ConvertTo-Json -InputObject $Body -Depth 6 -Compress)
}

function Wait-Run([string]$Id, [string]$Status) {
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    do {
        $run = Invoke-RestMethod "$base/runs/$Id" -TimeoutSec 5
        if ($run.status -eq $Status) { return $run }
        if ($run.status -in 'COMPLETED', 'FAILED') { throw "Unexpected run state: $($run | ConvertTo-Json -Compress)" }
        Start-Sleep -Milliseconds 250
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $Status. Last state: $($run | ConvertTo-Json -Compress)"
}

function Assert-ApprovalEvents([string]$BotId, [string]$ApprovalId, [string]$RunId) {
    $client = [System.Net.Http.HttpClient]::new()
    $cancel = [System.Threading.CancellationTokenSource]::new([TimeSpan]::FromSeconds(10))
    try {
        $response = $client.GetAsync("$base/bots/$BotId/stream", [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead, $cancel.Token).GetAwaiter().GetResult()
        $null = $response.EnsureSuccessStatusCode()
        $reader = [IO.StreamReader]::new($response.Content.ReadAsStream($cancel.Token))
        try {
            $seen = @{}
            do {
                $line = $reader.ReadLineAsync($cancel.Token).AsTask().GetAwaiter().GetResult()
                if ($null -eq $line) { throw 'SSE stream closed before the run completed.' }
                if ($line.StartsWith('event: ')) { $eventType = $line.Substring(7) }
                if ($line.StartsWith('data: ')) { $seen[$eventType] = $line.Substring(6) | ConvertFrom-Json }
            } until ($seen.run_completed.run_id -eq $RunId)
            Assert-True ($seen.approval_required.approval_id -eq $ApprovalId) 'SSE omitted the pending approval event.'
            Assert-True ($seen.approval_resolved.decision -eq 'APPROVED') 'SSE omitted the approval decision.'
            Assert-True ($seen.tool_end.tool_name -eq 'mock_external_send') 'SSE omitted the approved tool result.'
            Assert-True ($seen.token.content -match 'hello\.txt') 'SSE omitted the bot reply text.'
        } finally { $reader.Dispose(); $response.Dispose() }
    } finally { $client.Dispose(); $cancel.Dispose() }
}

foreach ($name in $variables.Keys) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $variables[$name].ToString(), 'Process')
}
try {
    Compose config --quiet control
    try {
        Compose up --build --detach --wait --wait-timeout 120 control
        Get-Content -LiteralPath (Join-Path $PSScriptRoot 'test_phase2_provider.py') -Raw |
            docker compose -f $compose -p $project exec -T control python -
        if ($LASTEXITCODE -ne 0) { throw 'The model adapter tests failed.' }
        $bot = Post "$base/bots" @{ name = 'Smoke test bot' }
        $queued = Post "$base/bots/$($bot.id)/messages" @{
            content = 'Create a file called hello.txt and then run a mock external send tool.'
        }
        $waiting = Wait-Run $queued.run_id 'WAITING_APPROVAL'
        $approval = Invoke-RestMethod "$base/approvals/$($waiting.approval_id)" -TimeoutSec 5
        Assert-True ($approval.status -eq 'PENDING' -and $approval.tool_name -eq 'mock_external_send') 'The mock send did not stop at approval.'
        $file = Post "$sandbox/files/read" @{ path = "bots/$($bot.id)/hello.txt" }
        Assert-True ($file.content -ceq 'Hello from Biyoo!') 'The registered file tool did not write the expected file.'
        $tools = (Invoke-RestMethod "$base/runs/$($queued.run_id)/tools" -TimeoutSec 5).tools
        Assert-True (@($tools | Where-Object tool_name -eq 'mock_external_send').Count -eq 0) 'The mock send executed before approval.'
        $overlap = Invoke-WebRequest "$base/bots/$($bot.id)/messages" -Method Post -ContentType 'application/json' `
            -Body '{"content":"Run a mock external send tool."}' -SkipHttpErrorCheck -TimeoutSec 5
        Assert-True ($overlap.StatusCode -eq 409) 'The bot accepted overlapping runs.'
        $invalidEdit = Invoke-WebRequest "$base/approvals/$($approval.id)/resolve" -Method Post -ContentType 'application/json' `
            -Body '{"decision":"APPROVED","modified_args":{"recipient":"other@example.invalid"}}' -SkipHttpErrorCheck -TimeoutSec 5
        Assert-True ($invalidEdit.StatusCode -eq 422) 'Approval accepted an edit to an uneditable field.'
        Write-Host 'PASS: a real file was written and the mock send is paused'

        Compose restart control
        Compose up --no-build --detach --wait --wait-timeout 90 control
        $after = Wait-Run $queued.run_id 'WAITING_APPROVAL'
        Assert-True ($after.approval_id -eq $approval.id) 'Restart did not preserve the original approval.'
        $null = Post "$base/approvals/$($approval.id)/resolve" @{ decision = 'APPROVED'; modified_args = @{ subject = 'Approved edit' } }
        $null = Wait-Run $queued.run_id 'COMPLETED'
        $duplicate = Invoke-WebRequest "$base/approvals/$($approval.id)/resolve" -Method Post -ContentType 'application/json' `
            -Body '{"decision":"APPROVED"}' -SkipHttpErrorCheck -TimeoutSec 5
        Assert-True ($duplicate.StatusCode -eq 409) 'A resolved approval accepted a second decision.'
        $tools = (Invoke-RestMethod "$base/runs/$($queued.run_id)/tools" -TimeoutSec 5).tools
        $mock = @($tools | Where-Object tool_name -eq 'mock_external_send')
        Assert-True ($mock.Count -eq 1 -and $mock[0].result.subject -eq 'Approved edit') 'Approved arguments were not applied exactly once.'
        Assert-ApprovalEvents $bot.id $approval.id $queued.run_id
        Write-Host 'PASS: restart, edited approval, one mock send, and replayed SSE events'

        $queued = Post "$base/bots/$($bot.id)/messages" @{ content = 'Run a mock external send tool.' }
        $waiting = Wait-Run $queued.run_id 'WAITING_APPROVAL'
        $null = Post "$base/approvals/$($waiting.approval_id)/resolve" @{ decision = 'REJECTED' }
        $null = Wait-Run $queued.run_id 'COMPLETED'
        $tools = (Invoke-RestMethod "$base/runs/$($queued.run_id)/tools" -TimeoutSec 5).tools
        Assert-True (@($tools | Where-Object tool_name -eq 'mock_external_send').Count -eq 0) 'Rejected work reached the tool executor.'
        Write-Host 'PASS: rejection completes the run without sending'
    } catch {
        docker compose -f $compose -p $project logs --tail 120 control postgres
        throw
    } finally {
        docker compose -f $compose -p $project down --volumes --rmi local
    }
} finally {
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process') }
}
