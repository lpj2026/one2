# Sync code to Aliyun ECS and restart app
# Run: cd D:\Daggregation; .\deploy.ps1

$ErrorActionPreference = "Stop"
$HostAlias = "my-aliyun-ecs"
$RemoteDir = "/opt/replenishment"
$LocalDir = $PSScriptRoot

Write-Host "[1/3] Testing SSH..." -ForegroundColor Cyan
ssh -o ConnectTimeout=15 $HostAlias "mkdir -p $RemoteDir && echo SSH_OK"
if ($LASTEXITCODE -ne 0) {
    Write-Host "SSH failed. Check key alibaba_ed25519 on server." -ForegroundColor Red
    exit 1
}

Write-Host "[2/3] Uploading files..." -ForegroundColor Cyan
scp "$LocalDir\app.py" "${HostAlias}:${RemoteDir}/"
scp "$LocalDir\requirements.txt" "${HostAlias}:${RemoteDir}/"
scp "$LocalDir\requirements-py36.txt" "${HostAlias}:${RemoteDir}/"
scp "$LocalDir\Dockerfile" "${HostAlias}:${RemoteDir}/"
scp "$LocalDir\.dockerignore" "${HostAlias}:${RemoteDir}/"
scp "$LocalDir\.env.example" "${HostAlias}:${RemoteDir}/"
scp -r "$LocalDir\services" "${HostAlias}:${RemoteDir}/"
scp -r "$LocalDir\static" "${HostAlias}:${RemoteDir}/"
scp -r "$LocalDir\scripts" "${HostAlias}:${RemoteDir}/"

Write-Host "[3/3] Restarting service on server..." -ForegroundColor Cyan
$remoteCmd = 'cd /opt/replenishment && pip3 install -r requirements-py36.txt -q 2>/dev/null; pkill -f "python3 app.py" 2>/dev/null; sleep 2; nohup python3 app.py >> app.log 2>&1 </dev/null & sleep 5; curl -s -o /dev/null -w "http:%{http_code}" http://127.0.0.1:8000/; echo; curl -s http://127.0.0.1:8000/ | head -c 200'
ssh $HostAlias $remoteCmd

Write-Host "Done. Open: http://8.137.177.25:8000" -ForegroundColor Green
