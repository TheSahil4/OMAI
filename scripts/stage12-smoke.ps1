$ErrorActionPreference = "Stop"
$content = "# OMAI Stage 12`n`nThe local vector infrastructure verification code is VECTOR-384-PERSIST."
$body = @{ text=$content; source="stage12-smoke"; filename="stage12-smoke.md"; user_id="control-plane-user"; session_id="control-plane"; workspace_id="default" } | ConvertTo-Json
$document = Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/v1/rag/documents/text" -ContentType "application/json" -Body $body
$deadline = (Get-Date).AddSeconds(120)
do {
    $status = Invoke-RestMethod "http://127.0.0.1:8000/api/v1/rag/documents/$($document.document_id)?user_id=control-plane-user"
    if ($status.status -eq "COMPLETE") { break }
    if ($status.status -eq "FAILED") { throw $status.error }
    Start-Sleep -Seconds 1
} while ((Get-Date) -lt $deadline)
$searchBody = @{ query="What is the vector verification code?"; user_id="control-plane-user"; session_id="control-plane"; workspace_id="default"; limit=5 } | ConvertTo-Json
$results = @(Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/v1/rag/search" -ContentType "application/json" -Body $searchBody)
$matches = @($results | Where-Object { $_.content -like "*VECTOR-384-PERSIST*" })
if ($matches.Count -eq 0) { throw "Expected document chunk was not retrieved." }
Write-Output "PASS document=$($document.document_id) chunks=$($status.chunk_count) results=$($results.Count)"
