# Monthly Literature Digest

A local-first monthly literature recommendation assistant for personal academic research.

It searches OpenAlex for your configured topics, keeps only papers from UTD24 / FT50 journals, writes local JSON snapshots, creates an email digest, and sends it through your own SMTP account.

## What Is Included

- `fetch.py`: monthly OpenAlex fetch, UTD24 / FT50 filtering, ranking, local JSON output, email sending.
- `config.json`: topics, keywords, search window, target journal lists, and email options.
- `run_monthly_digest.example.ps1`: local run script template. Copy it to `run_monthly_digest.ps1` and fill in your own credentials.
- `install_monthly_task.ps1`: optional Windows scheduled task installer.
- `.secrets.example.ps1`: optional secret template.
- `.gitignore`: blocks secrets, logs, cache, and local data.

No Python dependencies are required beyond the standard library.

## Setup

1. Get an OpenAlex API key.
2. Configure SMTP for your email provider.
3. Copy the run template:

```powershell
Copy-Item .\run_monthly_digest.example.ps1 .\run_monthly_digest.ps1
```

4. Edit `run_monthly_digest.ps1` and fill in:

```powershell
$env:OPENALEX_API_KEY = "your_openalex_api_key"
$env:ACADEMIC_CONTACT_EMAIL = "your_contact_email@example.com"
$env:REPORT_TO_EMAIL = "recipient@example.com"
$env:SMTP_HOST = "smtp.example.com"
$env:SMTP_PORT = "587"
$env:SMTP_USERNAME = "sender@example.com"
$env:SMTP_PASSWORD = "your_smtp_app_password"
$env:SMTP_FROM = "sender@example.com"
$env:SMTP_SSL = "false"
```

`run_monthly_digest.ps1` is ignored by Git. Do not commit it.

## Configure Topics

Edit `config.json`:

```json
{
  "name": "Supply Chain Resilience",
  "keywords": ["supply chain resilience", "disruption", "recovery", "risk"]
}
```

Add or remove objects in the `topics` array to change your research interests.

## Search Window

In `config.json`:

```json
"search": {
  "from_publication_date": "last_month",
  "sort": "relevance_score:desc",
  "max_results": 500,
  "page_size": 200,
  "max_pages_per_topic": 20,
  "max_no_new_target_pages": 5
}
```

Supported `from_publication_date` values:

- `last_month` or `last_30_days`
- `last_60_days`
- `last_90_days`
- a fixed date such as `2024-01-01`

## Run Manually

```powershell
.\run_monthly_digest.ps1
```

Output files are written to `data/`, which is ignored by Git.

## Run As An MCP Server

Install the MCP dependency:

```powershell
pip install -r requirements.txt
```

Start the server:

```powershell
python mcp_server.py
```

The server exposes tools such as:

- `list_topics`
- `add_topic`
- `remove_topic`
- `get_search_config`
- `update_search_config`
- `run_monthly_digest`
- `list_issues`
- `preview_latest_digest`

Use this mode when you want an MCP-compatible AI client to inspect topics, update configuration, run the digest, or preview local results.

## Install Monthly Windows Task

```powershell
.\install_monthly_task.ps1
```

Default schedule: day 1 of each month at 09:00.

Customize:

```powershell
.\install_monthly_task.ps1 -DayOfMonth 1 -RunTime "09:00"
```

## Safety Notes

- Do not commit API keys, SMTP passwords, authorization codes, logs, or `data/`.
- The tool stores only metadata, not full text.
- The fetcher uses a local `.lock` to avoid accidental concurrent runs.
- JSON files are written with temporary files plus atomic replacement.
- Checksums are written to `data/checksums.json`.
