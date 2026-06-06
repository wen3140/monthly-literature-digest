$ErrorActionPreference = "Stop"

# Copy this file to run_monthly_digest.ps1 and fill in your own values.
# Never commit run_monthly_digest.ps1.

$env:OPENALEX_API_KEY = "your_openalex_api_key"
$env:ACADEMIC_CONTACT_EMAIL = "your_academic_or_contact_email@example.com"
$env:REPORT_TO_EMAIL = "recipient@example.com"

# SMTP example. For QQ Mail, use smtp.qq.com / 465 / SSL true
# and use an SMTP authorization code, not your login password.
$env:SMTP_HOST = "smtp.example.com"
$env:SMTP_PORT = "587"
$env:SMTP_USERNAME = "sender@example.com"
$env:SMTP_PASSWORD = "your_smtp_app_password_or_authorization_code"
$env:SMTP_FROM = "sender@example.com"
$env:SMTP_SSL = "false"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
python fetch.py
