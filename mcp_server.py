from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

import fetch


mcp = FastMCP("monthly-literature-digest")

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
DATA_DIR = ROOT / "data"


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def load_config() -> dict[str, Any]:
    config = read_json(CONFIG_PATH, {})
    if not isinstance(config, dict):
        return {}
    return config


@mcp.tool()
def list_topics() -> dict[str, Any]:
    """List configured research topics and keywords."""
    config = load_config()
    topics = config.get("topics", [])
    return {"topics": topics if isinstance(topics, list) else []}


@mcp.tool()
def add_topic(name: str, keywords: list[str]) -> dict[str, Any]:
    """Add or replace a topic in config.json."""
    clean_name = str(name).strip()
    clean_keywords = [str(item).strip() for item in keywords if str(item).strip()]
    if not clean_name:
        return {"ok": False, "error": "Topic name is required."}
    if not clean_keywords:
        return {"ok": False, "error": "At least one keyword is required."}

    config = load_config()
    topics = config.get("topics", [])
    if not isinstance(topics, list):
        topics = []
    topics = [topic for topic in topics if not (isinstance(topic, dict) and topic.get("name") == clean_name)]
    topics.append({"name": clean_name, "keywords": clean_keywords})
    config["topics"] = topics
    write_json(CONFIG_PATH, config)
    return {"ok": True, "topic": {"name": clean_name, "keywords": clean_keywords}}


@mcp.tool()
def remove_topic(name: str) -> dict[str, Any]:
    """Remove a topic from config.json by name."""
    clean_name = str(name).strip()
    config = load_config()
    topics = config.get("topics", [])
    if not isinstance(topics, list):
        return {"ok": True, "removed": 0}
    kept = [topic for topic in topics if not (isinstance(topic, dict) and topic.get("name") == clean_name)]
    removed = len(topics) - len(kept)
    config["topics"] = kept
    write_json(CONFIG_PATH, config)
    return {"ok": True, "removed": removed}


@mcp.tool()
def get_search_config() -> dict[str, Any]:
    """Return current OpenAlex search settings."""
    config = load_config()
    search = config.get("search", {})
    return {"search": search if isinstance(search, dict) else {}}


@mcp.tool()
def update_search_config(
    from_publication_date: str | None = None,
    sort: str | None = None,
    max_pages_per_topic: int | None = None,
    max_no_new_target_pages: int | None = None,
) -> dict[str, Any]:
    """Update common search settings in config.json."""
    config = load_config()
    search = config.get("search", {})
    if not isinstance(search, dict):
        search = {}
    if from_publication_date is not None:
        search["from_publication_date"] = str(from_publication_date).strip()
    if sort is not None:
        search["sort"] = str(sort).strip()
    if max_pages_per_topic is not None:
        search["max_pages_per_topic"] = max(1, int(max_pages_per_topic))
    if max_no_new_target_pages is not None:
        search["max_no_new_target_pages"] = max(1, int(max_no_new_target_pages))
    config["search"] = search
    write_json(CONFIG_PATH, config)
    return {"ok": True, "search": search}


@mcp.tool()
def run_monthly_digest() -> dict[str, Any]:
    """Run the monthly literature digest once. Requires local environment variables/secrets."""
    exit_code = fetch.main()
    return {"ok": exit_code == 0, "exit_code": exit_code}


@mcp.tool()
def list_issues() -> dict[str, Any]:
    """List locally saved monthly digest issues."""
    index = read_json(DATA_DIR / "index.json", {"issues": []})
    return index if isinstance(index, dict) else {"issues": []}


@mcp.tool()
def preview_latest_digest(limit: int = 10) -> dict[str, Any]:
    """Preview the latest local digest without sending email."""
    index = read_json(DATA_DIR / "index.json", {"issues": []})
    issues = index.get("issues", []) if isinstance(index, dict) else []
    if not isinstance(issues, list) or not issues:
        return {"ok": False, "message": "No local digest found."}
    latest = issues[-1]
    if not isinstance(latest, dict):
        return {"ok": False, "message": "Invalid index entry."}
    issue_path = ROOT / str(latest.get("path", ""))
    issue = read_json(issue_path, {"papers": []})
    papers = issue.get("papers", []) if isinstance(issue, dict) else []
    if not isinstance(papers, list):
        papers = []
    return {
        "ok": True,
        "date": issue.get("date") if isinstance(issue, dict) else "",
        "count": issue.get("count") if isinstance(issue, dict) else len(papers),
        "papers": papers[: max(1, int(limit))],
    }


if __name__ == "__main__":
    mcp.run()
