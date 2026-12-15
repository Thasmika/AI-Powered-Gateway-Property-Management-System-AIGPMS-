# Puts nginx.conf from this folder on the live server.
# Refuses a file without the security settings, tests it on the server first,
# and puts the old settings back if the new ones do not work.

$required = 'server_tokens off', 'limit_req zone=aigpms_login', 'X-Frame-Options', 'client_max_body_size', 'proxy_pass http://127.0.0.1:8000'
$conf = Get-Content -Raw (Join-Path $PSScriptRoot 'nginx.conf')
foreach ($rule in $required) {
    if (-not $conf.Contains($rule)) { throw "nginx.conf is missing a security setting: $rule. Nothing was changed on the live server." }
}

Set-Location $PSScriptRoot
python scratch/ec2_connect.py | Out-Null
if ($LASTEXITCODE -ne 0) { throw "ec2_connect failed" }

scp -i my_temp_key -o StrictHostKeyChecking=no nginx.conf ubuntu@16.16.92.52:nginx.new
if ($LASTEXITCODE -ne 0) { throw "scp failed" }

$apply = 'F=$(readlink -f /etc/nginx/sites-enabled/aigpms) && sudo cp $F /home/ubuntu/nginx.previous && sudo cp /home/ubuntu/nginx.new $F && if sudo nginx -t; then sudo systemctl reload nginx; else sudo cp /home/ubuntu/nginx.previous $F; exit 1; fi'
ssh -i my_temp_key -o StrictHostKeyChecking=no ubuntu@16.16.92.52 $apply
if ($LASTEXITCODE -ne 0) { throw "The new settings did not work. The live server keeps the old ones." }

Write-Host "Server settings updated."
