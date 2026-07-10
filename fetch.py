from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import smtplib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
CONFIG_PATH = ROOT / "config.json"
INDEX_PATH = DATA_DIR / "index.json"
ARCHIVE_PATH = DATA_DIR / "archive_history.json"
CHECKSUMS_PATH = DATA_DIR / "checksums.json"
LOCK_PATH = ROOT / ".lock"
LOG_PATH = ROOT / "fetch.log"
OPENALEX_WORKS_URL = "https://api.openalex.org/works"
OPENALEX_SOURCES_URL = "https://api.openalex.org/sources"
LOCK_TTL_SECONDS = 10 * 60
RETAIN_ISSUES = 24
MAX_RESULTS = 500
PAGE_SIZE = 200
MAX_PAGES_PER_TOPIC = 20
MAX_EMPTY_PAGES = 3
MAX_NO_NEW_TARGET_PAGES = 5
MIN_REQUEST_DELAY_SECONDS = 2.0
MAX_REQUEST_DELAY_SECONDS = 4.0
SAFE_FIELDS = (
    "title",
    "venue",
    "url",
    "abstract",
    "date",
    "authors",
    "doi",
    "source",
    "collections",
    "topic",
    "score",
    "reason",
)


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for name in ("OPENALEX_API_KEY", "SMTP_PASSWORD"):
            secret = os.environ.get(name, "")
            if secret:
                text = text.replace(secret, f"[REDACTED_{name}]")
        return text[:500]


def configure_logging() -> logging.Logger:
    logger = logging.getLogger("monthly_literature_digest")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = RedactingFormatter("%(asctime)sZ %(levelname)s %(message)s")
    formatter.converter = time.gmtime
    for handler in (logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


LOGGER = configure_logging()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def safe_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def sanitize_error(error: BaseException) -> str:
    message = f"{type(error).__name__}: {error}"
    for name in ("OPENALEX_API_KEY", "SMTP_PASSWORD"):
        secret = os.environ.get(name, "")
        if secret:
            message = message.replace(secret, f"[REDACTED_{name}]")
    return message[:200]


def ensure_data_dir() -> None:
    os.makedirs("data", exist_ok=True)


def cleanup_fragments() -> None:
    ensure_data_dir()
    for pattern in ("*.tmp", "*.bak"):
        for path in DATA_DIR.glob(pattern):
            try:
                path.unlink()
                LOGGER.info("Cleaned stale fragment: %s", path.name)
            except OSError as error:
                LOGGER.warning("Could not clean stale fragment %s: %s", path.name, sanitize_error(error))


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError) as error:
        LOGGER.warning("Could not read %s: %s", path.name, sanitize_error(error))
        return default


def canonical_json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")


def update_checksum(path: Path, digest: str) -> None:
    checksums = read_json(CHECKSUMS_PATH, {})
    checksums[str(path.relative_to(ROOT)).replace("\\", "/")] = {
        "md5": digest,
        "updated_utc": utc_now().isoformat(),
    }
    raw = canonical_json_bytes(checksums)
    tmp_path = CHECKSUMS_PATH.with_suffix(CHECKSUMS_PATH.suffix + ".tmp")
    with tmp_path.open("wb") as file:
        file.write(raw)
        file.flush()
        os.fsync(file.fileno())
    os.replace(tmp_path, CHECKSUMS_PATH)


def atomic_write_json(path: Path, payload: Any, *, checksum: bool = True) -> str:
    ensure_data_dir()
    raw = canonical_json_bytes(payload)
    digest = hashlib.md5(raw).hexdigest()
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("wb") as file:
        file.write(raw)
        file.flush()
        os.fsync(file.fileno())
    os.replace(tmp_path, path)
    if checksum and path != CHECKSUMS_PATH:
        update_checksum(path, digest)
    return digest


def acquire_lock() -> bool:
    if LOCK_PATH.exists():
        raw = LOCK_PATH.read_text(encoding="utf-8", errors="replace").strip()
        try:
            lock_data = json.loads(raw)
            created = datetime.fromisoformat(str(lock_data.get("created_utc", "")).replace("Z", "+00:00"))
            age = (utc_now() - created).total_seconds()
        except (ValueError, TypeError, json.JSONDecodeError):
            age = LOCK_TTL_SECONDS + 1
        if age <= LOCK_TTL_SECONDS:
            print("警告：检测到 10 分钟内仍活跃的本地抓取锁，疑似已有进程运行。本次启动已优雅退出。")
            return False
        LOGGER.warning("Removing stale zombie lock.")
        LOCK_PATH.unlink(missing_ok=True)

    LOCK_PATH.write_text(
        json.dumps({"pid": os.getpid(), "created_utc": utc_now().isoformat()}, ensure_ascii=False),
        encoding="utf-8",
    )
    return True


def release_lock() -> None:
    try:
        LOCK_PATH.unlink(missing_ok=True)
    except OSError as error:
        LOGGER.warning("Could not release lock: %s", sanitize_error(error))


def month_key() -> str:
    now = utc_now()
    return f"{now.year:04d}-{now.month:02d}-01"


def normalize(value: str) -> str:
    return " ".join(value.strip().lower().split())


def iso_date_days_ago(days: int) -> str:
    return (utc_now() - timedelta(days=days)).date().isoformat()


def resolve_from_publication_date(value: str) -> str:
    text = safe_str(value).lower()
    if text in {"", "last_month", "last_30_days", "rolling_month"}:
        return iso_date_days_ago(30)
    if text in {"last_60_days", "two_months"}:
        return iso_date_days_ago(60)
    if text in {"last_90_days", "three_months"}:
        return iso_date_days_ago(90)
    return safe_str(value)


def load_config() -> dict[str, Any]:
    config = read_json(CONFIG_PATH, {})
    if not isinstance(config, dict):
        raise ValueError("config.json must be a JSON object.")
    return config


def topic_query(config: dict[str, Any]) -> str:
    topics = config.get("topics", [])
    keywords: list[str] = []
    if isinstance(topics, list):
        for topic in topics:
            if not isinstance(topic, dict):
                continue
            for keyword in topic.get("keywords", []):
                text = safe_str(keyword)
                if text and text.lower() not in {item.lower() for item in keywords}:
                    keywords.append(text)
    return " OR ".join(f'"{keyword}"' if " " in keyword else keyword for keyword in keywords[:25])


def topic_queries(config: dict[str, Any]) -> list[tuple[str, str]]:
    topics = config.get("topics", [])
    queries: list[tuple[str, str]] = []
    if not isinstance(topics, list):
        return queries
    for topic in topics:
        if not isinstance(topic, dict):
            continue
        name = safe_str(topic.get("name")) or "Topic"
        keywords = [safe_str(keyword) for keyword in topic.get("keywords", []) if safe_str(keyword)]
        if not keywords:
            continue
        query = " ".join(keywords[:12])
        queries.append((name, query))
    return queries


def simplify_query(query: str) -> str:
    cleaned = query.replace('"', " ").replace("(", " ").replace(")", " ").replace(" OR ", " ")
    return " ".join(cleaned.split())[:300]


def target_journals(config: dict[str, Any]) -> dict[str, set[str]]:
    journals = config.get("journals", {})
    result: dict[str, set[str]] = {"UTD24": set(), "FT50": set()}
    if not isinstance(journals, dict):
        return result
    for collection in result:
        values = journals.get(collection, [])
        if isinstance(values, list):
            result[collection] = {normalize(safe_str(item)) for item in values if safe_str(item)}
    return result


def journal_entries(config: dict[str, Any]) -> list[dict[str, str]]:
    journals = config.get("journals", {})
    if not isinstance(journals, dict):
        return []
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for collection in ("UTD24", "FT50"):
        values = journals.get(collection, [])
        if not isinstance(values, list):
            continue
        for value in values:
            name = safe_str(value)
            key = normalize(name)
            if not name or f"{collection}:{key}" in seen:
                continue
            seen.add(f"{collection}:{key}")
            entries.append({"collection": collection, "name": name})
    return entries


def search_config(config: dict[str, Any]) -> dict[str, Any]:
    raw = config.get("search")
    if not isinstance(raw, dict):
        raw = {}
    return {
        "collection_mode": safe_str(raw.get("collection_mode")) or "journal_first",
        "from_publication_date": resolve_from_publication_date(safe_str(raw.get("from_publication_date"))),
        "sort": safe_str(raw.get("sort")) or "relevance_score:desc",
        "max_results": max(1, int(raw.get("max_results", MAX_RESULTS))),
        "page_size": max(1, min(200, int(raw.get("page_size", PAGE_SIZE)))),
        "max_pages_per_topic": max(1, int(raw.get("max_pages_per_topic", MAX_PAGES_PER_TOPIC))),
        "max_no_new_target_pages": max(1, int(raw.get("max_no_new_target_pages", MAX_NO_NEW_TARGET_PAGES))),
    }


def abstract_from_index(index: Any) -> str:
    if not isinstance(index, dict):
        return ""
    words: list[str] = []
    for word, positions in index.items():
        if not isinstance(positions, list):
            continue
        for position in positions:
            if not isinstance(position, int) or position < 0:
                continue
            while len(words) <= position:
                words.append("")
            words[position] = safe_str(word)
    return " ".join(words).strip()


def fingerprint(paper: dict[str, Any]) -> str:
    basis = f"{paper.get('title', '')}|{paper.get('venue', '')}|{paper.get('date', '')}"
    return hashlib.md5(basis.encode("utf-8")).hexdigest()


def request_openalex(api_key: str, contact_email: str, query: str, page: int, options: dict[str, Any]) -> dict[str, Any]:
    time.sleep(random.uniform(MIN_REQUEST_DELAY_SECONDS, MAX_REQUEST_DELAY_SECONDS))
    safe_query = simplify_query(query)
    params = {
        "search": safe_query,
        "filter": f"type:article,from_publication_date:{options['from_publication_date']}",
        "sort": safe_str(options["sort"]),
        "per-page": str(options["page_size"]),
        "page": str(page),
        "api_key": api_key,
    }
    if contact_email:
        params["mailto"] = contact_email
    url = f"{OPENALEX_WORKS_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"LocalMonthlyLiteratureDigest/1.0 ({contact_email or 'local'})",
        },
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        return json.loads(response.read().decode("utf-8"))


def request_openalex_source(api_key: str, contact_email: str, journal_name: str) -> dict[str, Any]:
    time.sleep(random.uniform(MIN_REQUEST_DELAY_SECONDS, MAX_REQUEST_DELAY_SECONDS))
    params = {
        "search": journal_name,
        "per-page": "5",
        "api_key": api_key,
    }
    if contact_email:
        params["mailto"] = contact_email
    request = urllib.request.Request(
        f"{OPENALEX_SOURCES_URL}?{urllib.parse.urlencode(params)}",
        headers={"User-Agent": f"LocalMonthlyLiteratureDigest/1.0 ({contact_email or 'local'})"},
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        return json.loads(response.read().decode("utf-8"))


def request_openalex_journal_page(
    api_key: str,
    contact_email: str,
    source_id: str,
    page: int,
    options: dict[str, Any],
) -> dict[str, Any]:
    time.sleep(random.uniform(MIN_REQUEST_DELAY_SECONDS, MAX_REQUEST_DELAY_SECONDS))
    params = {
        "filter": f"type:article,from_publication_date:{options['from_publication_date']},primary_location.source.id:{source_id}",
        "sort": "publication_date:desc",
        "per-page": str(options["page_size"]),
        "page": str(page),
        "api_key": api_key,
    }
    if contact_email:
        params["mailto"] = contact_email
    request = urllib.request.Request(
        f"{OPENALEX_WORKS_URL}?{urllib.parse.urlencode(params)}",
        headers={"User-Agent": f"LocalMonthlyLiteratureDigest/1.0 ({contact_email or 'local'})"},
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        return json.loads(response.read().decode("utf-8"))


def parse_work(work: dict[str, Any], config: dict[str, Any], journal_sets: dict[str, set[str]]) -> dict[str, Any]:
    location = work.get("primary_location") if isinstance(work.get("primary_location"), dict) else {}
    source = location.get("source") if isinstance(location.get("source"), dict) else {}
    venue = safe_str(source.get("display_name"))
    normalized_venue = normalize(venue)
    collections = [name for name, values in journal_sets.items() if normalized_venue in values]
    authorships = work.get("authorships", [])
    authors = []
    if isinstance(authorships, list):
        for item in authorships[:4]:
            if isinstance(item, dict) and isinstance(item.get("author"), dict):
                author_name = safe_str(item["author"].get("display_name"))
                if author_name:
                    authors.append(author_name)

    paper = {
        "title": safe_str(work.get("title")),
        "venue": venue,
        "url": safe_str(work.get("doi") or work.get("id")),
        "abstract": abstract_from_index(work.get("abstract_inverted_index")),
        "date": safe_str(work.get("publication_date") or work.get("publication_year")),
        "authors": ", ".join(authors),
        "doi": safe_str(work.get("doi")),
        "source": "OpenAlex",
        "collections": collections,
    }
    topic, hits = best_topic(paper, config)
    paper["topic"] = topic
    paper["score"] = score_paper(paper, hits)
    paper["reason"] = build_reason(paper, hits)
    paper["fingerprint"] = fingerprint(paper)
    return {key: paper.get(key, "") for key in (*SAFE_FIELDS, "fingerprint")}


def load_source_cache() -> dict[str, str]:
    cache = read_json(DATA_DIR / "source_cache.json", {})
    return cache if isinstance(cache, dict) else {}


def save_source_cache(cache: dict[str, str]) -> None:
    atomic_write_json(DATA_DIR / "source_cache.json", cache)


def resolve_source_id(api_key: str, contact_email: str, journal_name: str, cache: dict[str, str]) -> str:
    key = normalize(journal_name)
    cached = safe_str(cache.get(key))
    if cached:
        return cached
    payload = request_openalex_source(api_key, contact_email, journal_name)
    results = payload.get("results", [])
    if not isinstance(results, list):
        return ""
    best_id = ""
    for item in results:
        if not isinstance(item, dict):
            continue
        display_name = safe_str(item.get("display_name"))
        if normalize(display_name) == key:
            best_id = safe_str(item.get("id"))
            break
        if not best_id:
            best_id = safe_str(item.get("id"))
    if best_id:
        cache[key] = best_id
        save_source_cache(cache)
    return best_id


def best_topic(paper: dict[str, Any], config: dict[str, Any]) -> tuple[str, list[str]]:
    text = " ".join(safe_str(paper.get(field)) for field in ("title", "abstract", "venue")).lower()
    best_name = "相关主题"
    best_hits: list[str] = []
    for topic in config.get("topics", []):
        if not isinstance(topic, dict):
            continue
        keywords = [safe_str(keyword) for keyword in topic.get("keywords", []) if safe_str(keyword)]
        hits = [keyword for keyword in keywords if keyword.lower() in text]
        if len(hits) > len(best_hits):
            best_name = safe_str(topic.get("name")) or "相关主题"
            best_hits = hits
    return best_name, best_hits


def score_paper(paper: dict[str, Any], hits: list[str]) -> int:
    score = len(hits) * 12
    collections = paper.get("collections", [])
    if isinstance(collections, list):
        score += 25 * len(collections)
    if safe_str(paper.get("abstract")):
        score += 5
    if safe_str(paper.get("date")).startswith(str(utc_now().year)):
        score += 8
    return min(score, 99)


def build_reason(paper: dict[str, Any], hits: list[str]) -> str:
    collections = paper.get("collections", [])
    collection_text = " / ".join(collections) if isinstance(collections, list) and collections else "topic candidate"
    hit_text = ", ".join(hits[:4]) if hits else safe_str(paper.get("topic"))
    return f"{collection_text}; topic match: {hit_text}"


def fetch_papers_keyword_first(api_key: str, contact_email: str, config: dict[str, Any], options: dict[str, Any]) -> list[dict[str, Any]]:
    queries = topic_queries(config)
    if not queries:
        fallback = topic_query(config)
        queries = [("All Topics", fallback)] if fallback else []
    if not queries:
        raise ValueError("config.json topics are empty.")
    journal_sets = target_journals(config)
    papers: list[dict[str, Any]] = []
    seen: set[str] = set()
    for query_name, query in queries:
        LOGGER.info("Searching topic: %s", query_name)
        empty_pages = 0
        no_new_target_pages = 0
        page = 1
        while len(papers) < options["max_results"] and page <= options["max_pages_per_topic"]:
            try:
                before_count = len(papers)
                payload = request_openalex(api_key, contact_email, query, page, options)
            except urllib.error.HTTPError as error:
                LOGGER.error("OpenAlex HTTP error for topic %s page %d: %s", query_name, page, sanitize_error(error))
                break
            except (urllib.error.URLError, json.JSONDecodeError, TimeoutError) as error:
                LOGGER.error("OpenAlex request failed: %s", sanitize_error(error))
                break
            results = payload.get("results", [])
            if not isinstance(results, list) or not results:
                empty_pages += 1
                if empty_pages >= MAX_EMPTY_PAGES:
                    break
            else:
                empty_pages = 0
            for work in results:
                if not isinstance(work, dict):
                    continue
                paper = parse_work(work, config, journal_sets)
                if not paper["title"] or not paper["collections"]:
                    continue
                digest = safe_str(paper.get("fingerprint"))
                if digest in seen:
                    continue
                seen.add(digest)
                papers.append(paper)
                if len(papers) >= options["max_results"]:
                    break
            if len(papers) == before_count:
                no_new_target_pages += 1
            else:
                no_new_target_pages = 0
            page += 1
            if empty_pages >= MAX_EMPTY_PAGES:
                break
            if no_new_target_pages >= options["max_no_new_target_pages"]:
                LOGGER.info("Stopping topic %s after %d pages without new target-journal matches.", query_name, no_new_target_pages)
                break
        if len(papers) >= options["max_results"]:
            break
    papers.sort(key=lambda item: (int(item.get("score", 0)), safe_str(item.get("date"))), reverse=True)
    return papers


def fetch_papers_journal_first(api_key: str, contact_email: str, config: dict[str, Any], options: dict[str, Any]) -> list[dict[str, Any]]:
    journal_sets = target_journals(config)
    entries = journal_entries(config)
    cache = load_source_cache()
    papers: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries:
        if len(papers) >= options["max_results"]:
            break
        journal_name = entry["name"]
        LOGGER.info("Scanning journal: %s", journal_name)
        try:
            source_id = resolve_source_id(api_key, contact_email, journal_name, cache)
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, TimeoutError) as error:
            LOGGER.error("Could not resolve OpenAlex source for %s: %s", journal_name, sanitize_error(error))
            continue
        if not source_id:
            LOGGER.warning("No OpenAlex source found for journal: %s", journal_name)
            continue
        empty_pages = 0
        page = 1
        while len(papers) < options["max_results"] and page <= options["max_pages_per_topic"]:
            try:
                payload = request_openalex_journal_page(api_key, contact_email, source_id, page, options)
            except urllib.error.HTTPError as error:
                LOGGER.error("OpenAlex journal scan HTTP error for %s page %d: %s", journal_name, page, sanitize_error(error))
                break
            except (urllib.error.URLError, json.JSONDecodeError, TimeoutError) as error:
                LOGGER.error("OpenAlex journal scan failed for %s: %s", journal_name, sanitize_error(error))
                break
            results = payload.get("results", [])
            if not isinstance(results, list) or not results:
                empty_pages += 1
                if empty_pages >= MAX_EMPTY_PAGES:
                    break
            else:
                empty_pages = 0
            for work in results:
                if not isinstance(work, dict):
                    continue
                paper = parse_work(work, config, journal_sets)
                if not paper["title"]:
                    continue
                digest = safe_str(paper.get("fingerprint"))
                if digest in seen:
                    continue
                seen.add(digest)
                papers.append(paper)
                if len(papers) >= options["max_results"]:
                    break
            page += 1
    papers.sort(key=lambda item: (int(item.get("score", 0)), safe_str(item.get("date"))), reverse=True)
    return papers


def fetch_papers(api_key: str, contact_email: str, config: dict[str, Any]) -> list[dict[str, Any]]:
    options = search_config(config)
    if safe_str(options.get("collection_mode")).lower() == "keyword_first":
        return fetch_papers_keyword_first(api_key, contact_email, config, options)
    return fetch_papers_journal_first(api_key, contact_email, config, options)

def rotate_index_if_needed(index: dict[str, Any]) -> dict[str, Any]:
    issues = index.get("issues", [])
    if not isinstance(issues, list) or len(issues) <= RETAIN_ISSUES:
        return index
    archive = read_json(ARCHIVE_PATH, {"issues": []})
    archive_issues = archive.get("issues", [])
    if not isinstance(archive_issues, list):
        archive_issues = []
    keep = issues[-RETAIN_ISSUES:]
    old = issues[:-RETAIN_ISSUES]
    archived_dates = set()
    for item in archive_issues:
        if isinstance(item, dict):
            entry = item.get("index_entry") if isinstance(item.get("index_entry"), dict) else item
            archived_dates.add(safe_str(entry.get("date")))
    for issue in old:
        if not isinstance(issue, dict):
            continue
        date = safe_str(issue.get("date"))
        if date and date not in archived_dates:
            archive_issues.append(
                {
                    "index_entry": issue,
                    "issue": read_json(DATA_DIR / f"{date}.json", {}),
                    "archived_utc": utc_now().isoformat(),
                }
            )
    archive["issues"] = archive_issues
    archive["updated_utc"] = utc_now().isoformat()
    atomic_write_json(ARCHIVE_PATH, archive)
    index["issues"] = keep
    index["archive"] = {
        "path": "data/archive_history.json",
        "archived_count": len(archive_issues),
        "updated_utc": archive["updated_utc"],
    }
    return index


def update_index(current_date: str, paper_count: int) -> None:
    index = read_json(INDEX_PATH, {"issues": []})
    issues = index.get("issues", [])
    if not isinstance(issues, list):
        issues = []
    issues = [issue for issue in issues if isinstance(issue, dict) and issue.get("date") != current_date]
    issues.append(
        {
            "date": current_date,
            "path": f"data/{current_date}.json",
            "paper_count": paper_count,
            "updated_utc": utc_now().isoformat(),
        }
    )
    issues.sort(key=lambda item: safe_str(item.get("date")))
    index["issues"] = issues
    atomic_write_json(INDEX_PATH, rotate_index_if_needed(index))


def build_email(issue: dict[str, Any], config: dict[str, Any]) -> tuple[str, str]:
    email_config = config.get("email") if isinstance(config.get("email"), dict) else {}
    raw_top_n = email_config.get("top_n", "all")
    papers = issue.get("papers", [])
    if not isinstance(papers, list):
        papers = []
    if safe_str(raw_top_n).lower() in {"", "0", "all", "全部"}:
        selected_papers = papers
    else:
        selected_papers = papers[: max(1, int(raw_top_n))]
    subject_prefix = safe_str(email_config.get("subject_prefix")) or "本月 UTD24 / FT50 文献推荐"
    subject = f"{subject_prefix} - {issue['date']}"
    lines = [
        subject,
        "",
        f"Generated UTC: {issue['generated_utc']}",
        f"Total target-journal matches: {issue['count']}",
        "",
    ]
    for index, paper in enumerate(selected_papers, start=1):
        collections = paper.get("collections", [])
        collection_text = " / ".join(collections) if isinstance(collections, list) else ""
        lines.extend(
            [
                f"{index}. {paper.get('title', '')}",
                f"   {paper.get('authors', '')}",
                f"   {paper.get('venue', '')} | {paper.get('date', '')} | {collection_text}",
                f"   Topic: {paper.get('topic', '')}; Score: {paper.get('score', '')}",
                f"   Why: {paper.get('reason', '')}",
                f"   Link: {paper.get('url', '')}",
                "",
            ]
        )
    return subject, "\n".join(lines)


def send_email(subject: str, body: str) -> bool:
    required = ["SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM", "REPORT_TO_EMAIL"]
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        LOGGER.warning("SMTP not configured; missing %s. Email body saved locally only.", ", ".join(missing))
        return False
    message = EmailMessage()
    message["From"] = os.environ["SMTP_FROM"]
    message["To"] = os.environ["REPORT_TO_EMAIL"]
    message["Subject"] = subject
    message.set_content(body)
    port = int(os.environ["SMTP_PORT"])
    use_ssl = os.environ.get("SMTP_SSL", "").lower() in {"1", "true", "yes"}
    if use_ssl:
        with smtplib.SMTP_SSL(os.environ["SMTP_HOST"], port, timeout=30) as smtp:
            smtp.login(os.environ["SMTP_USERNAME"], os.environ["SMTP_PASSWORD"])
            smtp.send_message(message)
    else:
        with smtplib.SMTP(os.environ["SMTP_HOST"], port, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(os.environ["SMTP_USERNAME"], os.environ["SMTP_PASSWORD"])
            smtp.send_message(message)
    LOGGER.info("Monthly digest sent to configured recipient.")
    return True


def write_email_draft(issue_date: str, subject: str, body: str) -> None:
    draft = {
        "subject": subject,
        "body": body,
        "generated_utc": utc_now().isoformat(),
        "sent": False,
    }
    atomic_write_json(DATA_DIR / f"{issue_date}-email-draft.json", draft)


def main() -> int:
    ensure_data_dir()
    cleanup_fragments()
    api_key = os.environ.get("OPENALEX_API_KEY")
    contact_email = os.environ.get("ACADEMIC_CONTACT_EMAIL", "")
    if not api_key:
        print("请先配置本地环境变量 OPENALEX_API_KEY，再运行 fetch.py。")
        return 1
    if not contact_email:
        print("请先配置本地环境变量 ACADEMIC_CONTACT_EMAIL，用于合规 User-Agent/mailto 标识。")
        return 1
    if not acquire_lock():
        return 0
    try:
        config = load_config()
        current_date = month_key()
        LOGGER.info("Fetching monthly digest for %s", current_date)
        papers = fetch_papers(api_key, contact_email, config)
        issue = {
            "date": current_date,
            "generated_utc": utc_now().isoformat(),
            "source": "OpenAlex API",
            "count": len(papers),
            "papers": papers,
        }
        atomic_write_json(DATA_DIR / f"{current_date}.json", issue)
        update_index(current_date, len(papers))
        subject, body = build_email(issue, config)
        write_email_draft(current_date, subject, body)
        sent = send_email(subject, body)
        if sent:
            status = read_json(DATA_DIR / f"{current_date}-email-draft.json", {})
            if isinstance(status, dict):
                status["sent"] = True
                status["sent_utc"] = utc_now().isoformat()
                atomic_write_json(DATA_DIR / f"{current_date}-email-draft.json", status)
        LOGGER.info("Completed monthly digest with %d target-journal papers.", len(papers))
        return 0
    finally:
        release_lock()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        LOGGER.error("Fatal error: %s", sanitize_error(error))
        raise SystemExit(1)

