# =============================================================================
# om_alert Webhook 代理启动脚本 (Windows PowerShell)
#
# 用法:
#   .\deploy\start_proxy.ps1                 启动代理 + Flask
#   .\deploy\start_proxy.ps1 -NgrokOnly      仅启动 ngrok（Flask 已手动启动）
# =============================================================================
param(
    [switch]$NgrokOnly
)

$ErrorActionPreference = "Stop"

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "  om_alert Webhook 公网代理" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan

# ---- 方案 A: Docker Nginx (推荐生产环境) ----
function Start-DockerNginx {
    Write-Host "`n[方案A] 启动 Docker Nginx 反向代理..." -ForegroundColor Yellow
    docker compose -f deploy/docker-compose.nginx.yml up -d
    Write-Host "  Nginx 代理地址: http://<公网IP>:8081/webhook" -ForegroundColor Green
    Write-Host "  (Docker 容器内通过 host.docker.internal 访问宿主机 8080)" -ForegroundColor Green
}

# ---- 方案 B: ngrok 快速测试 ----
function Start-Ngrok {
    Write-Host "`n[方案B] 启动 ngrok 隧道..." -ForegroundColor Yellow

    $ngrok = Get-Command ngrok -ErrorAction SilentlyContinue
    if (-not $ngrok) {
        Write-Host "  ngrok 未安装。" -ForegroundColor Red
        Write-Host "  下载: https://ngrok.com/download" -ForegroundColor Yellow
        Write-Host "  或使用: winget install ngrok.ngrok" -ForegroundColor Yellow
        return
    }

    # ngrok 将公网流量转发到本地 8080
    Start-Process -NoNewWindow ngrok -ArgumentList "http 8080"
    Start-Sleep -Seconds 3

    # 获取 ngrok 公网 URL
    try {
        $tunnels = Invoke-RestMethod -Uri "http://127.0.0.1:4040/api/tunnels" -ErrorAction SilentlyContinue
        $publicUrl = $tunnels.tunnels | Where-Object { $_.proto -eq "https" } | Select-Object -First 1
        if ($publicUrl) {
            Write-Host "  OM Webhook URL: $($publicUrl.public_url)/webhook" -ForegroundColor Green
            Write-Host "  健康检查 URL:  $($publicUrl.public_url)/health" -ForegroundColor Green
        } else {
            Write-Host "  ngrok 已启动，访问 http://127.0.0.1:4040 查看公网 URL" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  ngrok 已启动，访问 http://127.0.0.1:4040 查看公网 URL" -ForegroundColor Yellow
    }
}

# ---- 启动 Flask（如果还没启动） ----
if (-not $NgrokOnly) {
    Write-Host "`n启动 Flask webhook 服务..." -ForegroundColor Yellow
    Write-Host "  设置环境变量..." -ForegroundColor Gray
    $env:WEBHOOK_HOST = "127.0.0.1"
    $env:WEBHOOK_PORT = "8080"

    # 如果是正式执行记得带 --apply
    Start-Process python -ArgumentList "-m", "om_alert.main", "--mode", "webhook", "--apply"
    Write-Host "  Flask 已后台启动: http://127.0.0.1:8080" -ForegroundColor Green
}

# ---- 启动代理 ----
Start-DockerNginx
Start-Ngrok

Write-Host "`n============================================" -ForegroundColor Cyan
Write-Host "  启动完成！" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host "`n在 OpenMetadata UI → Settings → Webhook 中:"
Write-Host "  1. 创建 webhook，Event Type 选 'testCaseStatusUpdated'"
Write-Host "  2. URL 填入上面输出的公网 URL + /webhook"
Write-Host "  3. 点 Send Test 验证连通性"
Write-Host "  4. 确认 /health 返回 200"
