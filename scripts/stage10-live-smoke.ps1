$ErrorActionPreference = "Stop"
$body = @{
    request_id = "stage10-live-$([guid]::NewGuid())"
    user_id = "stage10-smoke-user"
    session_id = "stage10-smoke-session"
    prompt = "Create a three-step implementation plan for a Python CLI todo app and identify one likely failure risk."
    provider = "local"
    complexity = "complex"
    execution_profile = "bounded_live"
    timeout_ms = 120000
    max_steps = 3
    max_retries = 1
    max_tokens_per_call = 128
    privacy_classification = "PRIVATE"
} | ConvertTo-Json -Depth 10
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/orchestration/execute" `
    -ContentType "application/json" -Body $body | ConvertTo-Json -Depth 10
