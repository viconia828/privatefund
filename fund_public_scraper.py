from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html
import json
import http.cookiejar
import re
import sys
import time
import traceback
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib import error, parse, request


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "sources.csv"
DEFAULT_OUTPUT_ROOT = ROOT / "outputs"

DEFAULT_RISK_KEYWORDS = [
    "责令改正",
    "监管谈话",
    "警示函",
    "责令定期报告",
    "暂不受理",
    "暂停受理",
    "行政监管措施",
    "行政处罚",
    "市场禁入",
    "纪律处分",
    "自律措施",
    "异常经营",
    "失联机构",
    "被执行人",
    "失信",
]

DEFAULT_PRIORITY_TERMS = [
    "警示函",
    "行政处罚",
    "监管措施",
    "责令改正",
    "纪律处分",
    "自律措施",
    "暂不受理",
    "私募基金",
]

DEFAULT_AUDIT_SCOPE = {
    "lookback_days": 365,
    "forbidden_principle": (
        "最近一年，管理人及其高级管理人员因开展资产管理业务受到中国证监会及相关派出机构、"
        "基金业协会等相关机构采取责令改正、监管谈话、出具警示函、责令定期报告、暂不受理"
        "与行政许可有关的文件等行政监管措施或行政处罚。"
    ),
    "target_subjects": [
        "私募基金管理人",
        "法定代表人",
        "实际控制人",
        "董事",
        "监事",
        "高级管理人员",
        "合规风控负责人",
        "投资经理",
        "其他与产品管理相关人员",
    ],
}

DEFAULT_RETENTION_FIELDS = [
    "管理人名称",
    "统一社会信用代码/登记编号",
    "产品名称/备案编码",
    "人员姓名及职务",
    "处罚或措施类型",
    "作出机构",
    "决定日期/发布日期",
    "是否与资管业务相关",
    "原文标题及链接",
    "初步结论",
    "复核人及复核日期",
]


def now_local() -> dt.datetime:
    return dt.datetime.now().astimezone()


def safe_filename(value: str, max_len: int = 80) -> str:
    value = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", value).strip(" ._")
    value = re.sub(r"\s+", "_", value)
    if not value:
        value = "query"
    if len(value) > max_len:
        digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:8]
        value = value[: max_len - 9] + "_" + digest
    return value


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def parse_bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    text = str(value).strip().lower()
    if not text:
        return default
    return text in {"1", "true", "yes", "y", "是", "启用", "默认启用"}


def split_terms(value: str) -> list[str]:
    if not value:
        return []
    normalized = str(value).replace("；", "|").replace(";", "|").replace("、", "|")
    return [part.strip() for part in normalized.split("|") if part.strip()]


def csv_get(row: dict[str, str], *names: str) -> str:
    for name in names:
        value = row.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def load_sources_config(path: Path) -> dict[str, Any]:
    sources: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for index, row in enumerate(reader, start=2):
            if not any((value or "").strip() for value in row.values()):
                continue
            source_id = csv_get(row, "来源ID", "id") or safe_filename(csv_get(row, "数据源名称", "name"), 60)
            source_type = csv_get(row, "来源类型", "type")
            source = {
                "id": source_id,
                "category": csv_get(row, "类别", "category"),
                "name": csv_get(row, "数据源名称", "name"),
                "type": source_type,
                "enabled_by_default": parse_bool(csv_get(row, "默认启用", "enabled_by_default"), default=True),
                "url": csv_get(row, "链接", "url"),
                "base_url": csv_get(row, "基础地址", "base_url"),
                "search_path": csv_get(row, "搜索路径", "search_path") or "/guestweb4/s",
                "site_code": csv_get(row, "站点代码", "site_code"),
                "manager_query_path": csv_get(row, "管理人接口路径", "manager_query_path"),
                "cancelled_manager_path": csv_get(row, "注销接口路径", "cancelled_manager_path"),
                "home_url": csv_get(row, "首页链接", "home_url"),
                "purpose": csv_get(row, "用途说明", "purpose"),
                "keyword_terms": split_terms(csv_get(row, "固定关键词组合", "keyword_terms")),
                "manual_steps": split_terms(csv_get(row, "人工核验步骤", "manual_steps")),
                "target_sections": split_terms(csv_get(row, "核验栏目", "target_sections")),
                "machine_search_urls": split_terms(csv_get(row, "机搜URL模板", "machine_search_urls")),
                "row_number": index,
            }
            if source["base_url"] and not source["url"]:
                source["url"] = source["base_url"]
            if source["url"] and not source["base_url"]:
                parsed = parse.urlparse(source["url"])
                if parsed.scheme and parsed.netloc:
                    source["base_url"] = f"{parsed.scheme}://{parsed.netloc}"
            if not source["home_url"]:
                source["home_url"] = source["url"] or source["base_url"]
            sources.append(source)
    return {
        "version": f"csv:{path.name}",
        "source_file": str(path),
        "audit_scope": DEFAULT_AUDIT_SCOPE,
        "retention_fields": DEFAULT_RETENTION_FIELDS,
        "risk_keywords": DEFAULT_RISK_KEYWORDS,
        "priority_search_terms": DEFAULT_PRIORITY_TERMS,
        "sources": sources,
    }


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def compact_text(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def strip_html(value: str) -> str:
    value = re.sub(r"(?is)<script.*?</script>", " ", value)
    value = re.sub(r"(?is)<style.*?</style>", " ", value)
    value = re.sub(r"(?s)<[^>]+>", " ", value)
    return compact_text(html.unescape(value))


def normalize_subject_text(value: str) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"\s+", "", value)
    value = value.replace("“", "").replace("”", "").replace('"', "")
    value = value.replace("'", "").replace("‘", "").replace("’", "")
    return value.lower()


def contains_subject(text: str, subject: str) -> bool:
    subject_norm = normalize_subject_text(subject)
    if not subject_norm:
        return False
    return subject_norm in normalize_subject_text(text)


def build_subject_search_word(subject: str, term: str) -> str:
    term = (term or "").strip()
    if not term:
        return subject
    if "{主体}" in term or "{subject}" in term:
        return term.replace("{主体}", subject).replace("{subject}", subject)
    return f"{subject} {term}"


def render_template(value: str, subject: str) -> str:
    encoded = parse.quote(subject)
    return (
        (value or "")
        .replace("{主体_URL}", encoded)
        .replace("{subject_url}", encoded)
        .replace("{主体}", subject)
        .replace("{subject}", subject)
    )


def extract_snippet(text: str, terms: list[str], radius: int = 90) -> str:
    clean = compact_text(text)
    positions = [clean.find(term) for term in terms if term and clean.find(term) >= 0]
    if not positions:
        return clean[: radius * 2]
    idx = min(positions)
    start = max(0, idx - radius)
    end = min(len(clean), idx + radius)
    prefix = "..." if start else ""
    suffix = "..." if end < len(clean) else ""
    return prefix + clean[start:end] + suffix


def parse_possible_date(text: str) -> str:
    patterns = [
        r"(20\d{2})[-./年](\d{1,2})[-./月](\d{1,2})日?",
        r"(20\d{2})(\d{2})(\d{2})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text or "")
        if match:
            y, m, d = match.groups()
            try:
                return dt.date(int(y), int(m), int(d)).isoformat()
            except ValueError:
                continue
    return ""


def is_recent(date_text: str, lookback_days: int) -> str:
    if not date_text:
        return "未知"
    try:
        seen = dt.date.fromisoformat(date_text)
    except ValueError:
        return "未知"
    cutoff = dt.date.today() - dt.timedelta(days=lookback_days)
    return "是" if seen >= cutoff else "否"


class LinkExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[dict[str, str]] = []
        self._current: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        attr = {k.lower(): v or "" for k, v in attrs}
        self._current = {
            "href": attr.get("href", ""),
            "title": attr.get("title", ""),
            "text_parts": [],
        }

    def handle_data(self, data: str) -> None:
        if self._current is not None:
            self._current["text_parts"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() != "a" or self._current is None:
            return
        text = compact_text("".join(self._current["text_parts"]))
        self.links.append(
            {
                "href": self._current["href"],
                "title": compact_text(self._current["title"] or text),
                "text": text,
            }
        )
        self._current = None


def extract_links(body: str, base_url: str) -> list[dict[str, str]]:
    parser = LinkExtractor()
    parser.feed(body or "")
    links = []
    for item in parser.links:
        href = item.get("href", "").strip()
        if not href or href.startswith("javascript:") or href.startswith("#"):
            continue
        text = compact_text(item.get("title") or item.get("text") or href)
        if not text or text in {"首页", "更多", "下一页", "上一页", "返回"}:
            continue
        links.append(
            {
                "title": text,
                "url": parse.urljoin(base_url, href),
            }
        )
    return links


def parse_attr(attrs: str, name: str) -> str:
    pattern = rf"""{re.escape(name)}\s*=\s*(['"])(.*?)\1"""
    match = re.search(pattern, attrs or "", flags=re.I | re.S)
    return html.unescape(match.group(2)).strip() if match else ""


def extract_csrc_search_items(body: str, base_url: str) -> list[dict[str, str]]:
    """Extract CSRC search result rows with local snippets.

    CSRC search pages repeat the original query in the header, so using the
    whole page text can create false subject matches. This keeps each title
    paired only with its nearby summary/date block.
    """
    anchors = [
        m
        for m in re.finditer(r"(?is)<a\b(?P<attrs>[^>]*)>(?P<body>.*?)</a>", body or "")
        if "titleSelf" in m.group("attrs") or "permitT" in m.group("attrs")
    ]
    items: list[dict[str, str]] = []
    for idx, match in enumerate(anchors):
        attrs = match.group("attrs")
        href = parse_attr(attrs, "href")
        if not href:
            continue
        candidates = [match.end() + 1200]
        if idx + 1 < len(anchors):
            candidates.append(anchors[idx + 1].start())
        for marker in ("<!--相似文章 end-->", '<div class="wordGuide', '<div class="page'):
            marker_idx = (body or "").find(marker, match.end())
            if marker_idx >= 0:
                candidates.append(marker_idx)
        block_end = min(candidates)
        block = (body or "")[match.start() : block_end]
        title = parse_attr(attrs, "title") or strip_html(match.group("body"))
        local_text = strip_html(block)
        items.append(
            {
                "title": compact_text(title),
                "url": parse.urljoin(base_url, href),
                "snippet": extract_snippet(local_text, [title], radius=180) if title else local_text[:360],
                "local_text": local_text,
            }
        )
    return items


@dataclass
class FetchResult:
    ok: bool
    url: str
    status: int = 0
    body: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    error: str = ""
    elapsed_seconds: float = 0.0


class HttpClient:
    def __init__(self, timeout: int, delay: float, output_dir: Path) -> None:
        self.timeout = timeout
        self.delay = delay
        self.output_dir = output_dir
        self.raw_dir = output_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = request.build_opener(request.HTTPCookieProcessor(self.cookie_jar))
        self.user_agent = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0 Safari/537.36"
        )

    def fetch(
        self,
        url: str,
        method: str = "GET",
        form: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> FetchResult:
        data: bytes | None = None
        req_headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
        }
        if headers:
            req_headers.update(headers)
        if form is not None:
            data = parse.urlencode(form).encode("utf-8")
            req_headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json; charset=UTF-8"
            req_headers["Accept"] = "application/json,text/javascript,*/*;q=0.8"
        started = time.time()
        try:
            req = request.Request(url, data=data, headers=req_headers, method=method.upper())
            with self.opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                try:
                    body = raw.decode(charset, errors="replace")
                except LookupError:
                    body = raw.decode("utf-8", errors="replace")
                result = FetchResult(
                    ok=True,
                    url=resp.geturl(),
                    status=getattr(resp, "status", 200),
                    body=body,
                    headers=dict(resp.headers.items()),
                    elapsed_seconds=time.time() - started,
                )
        except error.HTTPError as exc:
            try:
                raw = exc.read()
                body = raw.decode("utf-8", errors="replace")
            except Exception:
                body = ""
            result = FetchResult(
                ok=False,
                url=url,
                status=exc.code,
                body=body,
                error=f"HTTP {exc.code}: {exc.reason}",
                elapsed_seconds=time.time() - started,
            )
        except Exception as exc:
            result = FetchResult(
                ok=False,
                url=url,
                error=f"{type(exc).__name__}: {exc}",
                elapsed_seconds=time.time() - started,
            )
        if self.delay > 0:
            time.sleep(self.delay)
        return result

    def save_raw(self, source_id: str, label: str, result: FetchResult) -> str:
        suffix = "json" if looks_like_json(result.body) else "html"
        name = safe_filename(f"{source_id}_{label}", 120) + "." + suffix
        path = self.raw_dir / name
        path.write_text(result.body or result.error, encoding="utf-8")
        return str(path.relative_to(self.output_dir))


def looks_like_json(value: str) -> bool:
    stripped = (value or "").lstrip()
    return stripped.startswith("{") or stripped.startswith("[")


@dataclass
class RunContext:
    query: str
    output_dir: Path
    config: dict[str, Any]
    max_results: int
    timeout: int
    delay: float
    full_local: bool
    include_auxiliary: bool
    lookback_days: int
    started_at: str
    errors: list[dict[str, str]] = field(default_factory=list)

    @property
    def risk_keywords(self) -> list[str]:
        return list(self.config.get("risk_keywords", []))

    @property
    def priority_terms(self) -> list[str]:
        return list(self.config.get("priority_search_terms", []))


def result_record(
    ctx: RunContext,
    source: dict[str, Any],
    title: str,
    url: str,
    summary: str,
    match_type: str,
    raw: dict[str, Any] | None = None,
    date_text: str = "",
) -> dict[str, Any]:
    full_text = " ".join([title, summary])
    risk_hits = [kw for kw in ctx.risk_keywords if kw in full_text]
    parsed_date = date_text or parse_possible_date(full_text)
    recent = is_recent(parsed_date, ctx.lookback_days)
    if match_type in {"manual_reference", "source_error"}:
        conclusion = "需人工复核"
    elif risk_hits and recent == "是":
        conclusion = "可能命中禁止原则，待人工复核"
    elif risk_hits:
        conclusion = "发现风险关键词，日期或主体关联待核验"
    else:
        conclusion = "发现相关记录，待人工复核"
    return {
        "query": ctx.query,
        "source_id": source.get("id", ""),
        "source_category": source.get("category", ""),
        "source_name": source.get("name", ""),
        "match_type": match_type,
        "title": compact_text(title),
        "url": url,
        "summary": compact_text(summary),
        "date": parsed_date,
        "within_lookback": recent,
        "risk_keywords": risk_hits,
        "preliminary_conclusion": conclusion,
        "raw": raw or {},
    }


def add_error(ctx: RunContext, source: dict[str, Any], message: str, url: str = "") -> None:
    ctx.errors.append(
        {
            "source_id": source.get("id", ""),
            "source_name": source.get("name", ""),
            "url": url or source.get("url", ""),
            "error": message,
        }
    )


def looks_blocked_or_captcha(text: str) -> str:
    normalized = compact_text(text)
    checks = [
        ("图片验证码", "图片验证码"),
        ("验证码", "验证码"),
        ("captcha", "验证码"),
        ("滑块", "滑块验证"),
        ("安全验证", "安全验证"),
        ("访问过于频繁", "访问频率限制"),
        ("__jsl_clearance", "JS clearance"),
        ("document.cookie", "JS clearance"),
        ("window['$_ts']", "反自动化脚本"),
        ("请开启JavaScript", "需要 JavaScript"),
        ("请启用JavaScript", "需要 JavaScript"),
    ]
    lowered = normalized.lower()
    for token, reason in checks:
        haystack = lowered if token.isascii() else normalized
        needle = token.lower() if token.isascii() else token
        if needle in haystack:
            return reason
    return ""


def has_negative_signal(text: str, terms: list[str]) -> bool:
    clean = compact_text(text)
    negative_words = [
        "暂无",
        "暂无数据",
        "暂无记录",
        "无相关记录",
        "没有找到",
        "未查询到",
        "未检索到",
        "没有相关",
        "无匹配",
        "查询无结果",
        "0条",
        "共0条",
    ]
    if any(word in clean for word in negative_words):
        return True
    for term in terms:
        idx = clean.find(term)
        if idx < 0:
            continue
        window = clean[max(0, idx - 40) : min(len(clean), idx + len(term) + 80)]
        if any(word in window for word in negative_words):
            return True
    return False


def machine_no_hit_record(
    ctx: RunContext,
    source: dict[str, Any],
    searched_urls: list[str],
    raw_files: list[str],
    reason: str,
) -> dict[str, Any]:
    record = result_record(
        ctx,
        source,
        f"{source['name']} 机搜未命中",
        searched_urls[0] if searched_urls else source.get("url", ""),
        reason,
        "machine_no_hit",
        raw={"searched_urls": searched_urls, "raw_files": raw_files},
    )
    record["risk_keywords"] = []
    record["preliminary_conclusion"] = "机搜未命中"
    record["within_lookback"] = "不适用"
    return record


def machine_hit_record(
    ctx: RunContext,
    source: dict[str, Any],
    title: str,
    url: str,
    summary: str,
    raw: dict[str, Any],
) -> dict[str, Any]:
    record = result_record(ctx, source, title, url, summary, "machine_search_hit", raw=raw)
    if not record["risk_keywords"]:
        record["risk_keywords"] = [kw for kw in source.get("keyword_terms", []) if kw in summary]
    record["preliminary_conclusion"] = "机搜疑似命中，待人工复核"
    return record


def run_amac_manager_api(ctx: RunContext, source: dict[str, Any], client: HttpClient) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    base = source["base_url"].rstrip("/")
    manager_page = f"{base}/amac-infodisc/res/pof/manager/managerList.html"
    warmup = client.fetch(manager_page)
    client.save_raw(source["id"], "manager_page", warmup)
    body = {
        "keyword": ctx.query,
        "fundName": ctx.query,
        "regiProvinceFsc": "province",
        "offiProvinceFsc": "province",
        "establishDate": {"from": "1900-01-01", "to": "9999-01-01"},
        "registerDate": {"from": "1900-01-01", "to": "9999-01-01"},
    }
    endpoints = [
        ("manager_registry", source["manager_query_path"], body),
        ("cancelled_manager", source["cancelled_manager_path"], {"keyword": ctx.query}),
    ]
    for match_type, path, payload in endpoints:
        url = f"{base}{path}?page=0&size={ctx.max_results}"
        resp = client.fetch(
            url,
            method="POST",
            json_body=payload,
            headers={
                "Origin": base,
                "Referer": manager_page,
                "X-Requested-With": "XMLHttpRequest",
            },
        )
        raw_path = client.save_raw(source["id"], match_type, resp)
        if not resp.ok:
            add_error(ctx, source, f"{match_type} 请求失败: {resp.error}", url)
            continue
        try:
            data = json.loads(resp.body)
        except json.JSONDecodeError:
            add_error(ctx, source, f"{match_type} 返回不是 JSON，已保存 {raw_path}", url)
            continue
        for item in data.get("content", [])[: ctx.max_results]:
            name = item.get("managerName") or item.get("orgName") or item.get("name") or "中基协记录"
            subject_text = " ".join(
                str(item.get(key) or "")
                for key in (
                    "managerName",
                    "orgName",
                    "name",
                    "registerNo",
                    "orgCode",
                    "unifiedSocialCreditCode",
                    "artificialPersonName",
                )
            )
            if not contains_subject(subject_text, ctx.query):
                continue
            item_url = item.get("url", "")
            if not item_url and item.get("userTenantId") and match_type == "cancelled_manager":
                item_url = f"/amac-infodisc/res/cancelled/manager/{item['userTenantId']}.html"
            item_url = parse.urljoin(base, item_url) if item_url else source["home_url"]
            summary_parts = [
                f"登记编号/机构代码: {item.get('registerNo') or item.get('orgCode') or ''}",
                f"法定代表人: {item.get('artificialPersonName') or ''}",
                f"登记日期: {format_amac_date(item.get('registerDate') or item.get('orgSignDate'))}",
                f"注销日期: {format_amac_date(item.get('cancelDate'))}",
                f"主要投资类型: {item.get('primaryInvestType') or ''}",
                f"注册地址: {item.get('regAdrAgg') or ''}",
                f"办公地址: {item.get('officeAdrAgg') or ''}",
                f"产品数量: {item.get('fundCount') if item.get('fundCount') is not None else ''}",
                f"特殊提示: {'是' if item.get('hasSpecialTips') else '否'}",
                f"诚信提示: {'是' if item.get('hasCreditTips') else '否'}",
            ]
            date_text = format_amac_date(item.get("registerDate") or item.get("orgSignDate") or item.get("cancelDate"))
            results.append(
                result_record(
                    ctx,
                    source,
                    name,
                    item_url,
                    "；".join(part for part in summary_parts if not part.endswith(": ")),
                    match_type,
                    raw={**item, "raw_file": raw_path},
                    date_text=date_text,
                )
            )
    return results


def format_amac_date(value: Any) -> str:
    if value in (None, "", 0):
        return ""
    if isinstance(value, (int, float)):
        # AMAC dates are often Java epoch milliseconds.
        if value > 10_000_000_000:
            try:
                return dt.datetime.fromtimestamp(value / 1000).date().isoformat()
            except (OverflowError, OSError, ValueError):
                return str(value)
    return str(value)


def discover_csrc_form(ctx: RunContext, source: dict[str, Any], client: HttpClient) -> tuple[str, str]:
    site_code = source.get("site_code", "")
    column = "全部"
    if site_code:
        return site_code, column
    index_url = source.get("url", "")
    if not index_url:
        return "", column
    resp = client.fetch(index_url)
    client.save_raw(source["id"], "index", resp)
    if not resp.ok:
        add_error(ctx, source, f"证监局首页读取失败，无法发现 siteCode: {resp.error}", index_url)
        return "", column
    site_match = re.search(r'name=["\']siteCode["\'][^>]*value=["\']([^"\']+)["\']', resp.body)
    col_match = re.search(r'name=["\']column["\'][^>]*value=["\']([^"\']+)["\']', resp.body)
    if site_match:
        site_code = html.unescape(site_match.group(1))
    if col_match:
        column = html.unescape(col_match.group(1))
    if not site_code:
        add_error(ctx, source, "未在页面中发现 siteCode，将使用证监会全站检索参数。", index_url)
        site_code = "bm56000001"
    return site_code, column


def run_csrc_guest_search(ctx: RunContext, source: dict[str, Any], client: HttpClient) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    index_url = source["url"]
    search_url = parse.urljoin(index_url, source.get("search_path", "/guestweb4/s"))
    site_code, column = discover_csrc_form(ctx, source, client)
    seen_urls: set[str] = set()

    def search_once(word: str) -> list[dict[str, Any]]:
        form = {
            "searchWord": word,
            "uc": "1",
            "siteCode": site_code,
            "column": column or "全部",
        }
        resp = client.fetch(search_url, method="POST", form=form, headers={"Referer": index_url})
        raw_path = client.save_raw(source["id"], f"search_{word}", resp)
        if not resp.ok:
            add_error(ctx, source, f"证监会检索失败: {resp.error}", search_url)
            return []
        search_items = extract_csrc_search_items(resp.body, resp.url or search_url)
        if not search_items:
            search_items = [
                {
                    "title": link["title"],
                    "url": link["url"],
                    "snippet": link["title"],
                    "local_text": f"{link['title']} {link['url']}",
                }
                for link in extract_links(resp.body, resp.url or search_url)
            ]
        matched = 0
        word_results: list[dict[str, Any]] = []
        for item in search_items:
            title = item["title"]
            url = item["url"]
            if url in seen_urls:
                continue
            local_text = " ".join([item.get("title", ""), item.get("url", ""), item.get("local_text", "")])
            if not contains_subject(local_text, ctx.query):
                continue
            seen_urls.add(url)
            snippet = item.get("snippet") or extract_snippet(local_text, [ctx.query] + ctx.risk_keywords)
            word_results.append(
                result_record(
                    ctx,
                    source,
                    title,
                    url,
                    snippet,
                    "csrc_search_result",
                    raw={"search_word": word, "raw_file": raw_path},
                )
            )
            matched += 1
            if matched >= ctx.max_results:
                break
        return word_results

    subject_results = search_once(ctx.query)
    if not subject_results:
        return []
    results.extend(subject_results)

    keyword_terms = source.get("keyword_terms") or ctx.priority_terms
    for term in keyword_terms:
        results.extend(search_once(build_subject_search_word(ctx.query, term)))
    return results


def run_static_index(ctx: RunContext, source: dict[str, Any], client: HttpClient) -> list[dict[str, Any]]:
    resp = client.fetch(source["url"])
    raw_path = client.save_raw(source["id"], "index", resp)
    if not resp.ok:
        add_error(ctx, source, f"静态栏目读取失败: {resp.error}", source["url"])
        return []
    page_text = strip_html(resp.body)
    if not contains_subject(page_text, ctx.query):
        return []
    links = extract_links(resp.body, resp.url or source["url"])
    results: list[dict[str, Any]] = []
    terms = [ctx.query] + ctx.risk_keywords
    for link in links:
        title = link["title"]
        if not contains_subject(title, ctx.query):
            continue
        results.append(
            result_record(
                ctx,
                source,
                title,
                link["url"],
                extract_snippet(page_text, terms),
                "static_index_link",
                raw={"raw_file": raw_path},
            )
        )
        if len(results) >= ctx.max_results:
            break
    if not results and ctx.query in page_text:
        results.append(
            result_record(
                ctx,
                source,
                f"{source['name']} 页面正文命中",
                resp.url or source["url"],
                extract_snippet(page_text, [ctx.query] + ctx.risk_keywords),
                "static_index_text",
                raw={"raw_file": raw_path},
            )
        )
    return results


def manual_reference(ctx: RunContext, source: dict[str, Any]) -> dict[str, Any]:
    steps = source.get("manual_steps") or [
        "打开来源首页。",
        "在首页搜索框输入本次查询主体。",
        "如出现验证码、滑块、登录态或公司选择页，按页面要求人工完成。",
        "进入主体详情页后，核验是否存在本次口径关注的处罚、失信或异常栏目记录。",
    ]
    target_sections = source.get("target_sections") or source.get("keyword_terms") or []
    summary_parts = [
        f"人工核验对象：{ctx.query}",
        "操作步骤：" + "；".join(steps),
    ]
    if target_sections:
        summary_parts.append("重点核验栏目：" + "、".join(target_sections))
    if source.get("purpose"):
        summary_parts.append("用途说明：" + source["purpose"])
    record = result_record(
        ctx,
        source,
        f"{source['name']} 人工搜索核验任务",
        source.get("url", ""),
        "；".join(summary_parts),
        "manual_reference",
        raw={
            "query_to_enter": ctx.query,
            "manual_steps": steps,
            "target_sections": target_sections,
        },
    )
    record["risk_keywords"] = []
    record["preliminary_conclusion"] = "需人工搜索核验"
    return record


def manual_search_fallback(
    ctx: RunContext,
    source: dict[str, Any],
    reason: str,
    attempts: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    record = manual_reference(ctx, source)
    record["summary"] = compact_text(f"机搜未能完成：{reason}；{record['summary']}")
    record["raw"]["machine_attempts"] = attempts or []
    record["raw"]["machine_fallback_reason"] = reason
    return record


def run_manual_search(ctx: RunContext, source: dict[str, Any], client: HttpClient) -> list[dict[str, Any]]:
    templates = source.get("machine_search_urls") or []
    target_terms = source.get("target_sections") or source.get("keyword_terms") or ctx.risk_keywords
    if not templates:
        return [manual_search_fallback(ctx, source, "未配置机搜URL模板")]

    attempts: list[dict[str, str]] = []
    searched_urls: list[str] = []
    raw_files: list[str] = []
    saw_successful_page = False
    saw_subject = False

    for index, template in enumerate(templates, start=1):
        url = render_template(template, ctx.query)
        searched_urls.append(url)
        resp = client.fetch(url, method="GET", headers={"Referer": source.get("url", "")})
        raw_path = client.save_raw(source["id"], f"machine_search_{index}", resp)
        raw_files.append(raw_path)
        page_text = strip_html(resp.body)
        block_reason = looks_blocked_or_captcha(resp.body or page_text)
        attempts.append(
            {
                "url": url,
                "ok": str(resp.ok),
                "status": str(resp.status),
                "raw_file": raw_path,
                "blocked_reason": block_reason,
            }
        )
        if not resp.ok:
            continue
        if block_reason:
            return [manual_search_fallback(ctx, source, block_reason, attempts)]

        saw_successful_page = True
        local_subject = contains_subject(page_text, ctx.query)
        saw_subject = saw_subject or local_subject
        term_hits = [term for term in target_terms if term and term in page_text]
        negative = has_negative_signal(page_text, target_terms)

        if local_subject and term_hits and not negative:
            return [
                machine_hit_record(
                    ctx,
                    source,
                    f"{source['name']} 机搜疑似命中",
                    resp.url or url,
                    extract_snippet(page_text, [ctx.query] + term_hits, radius=140),
                    {
                        "searched_url": url,
                        "raw_file": raw_path,
                        "target_hits": term_hits,
                        "attempts": attempts,
                    },
                )
            ]

    if not saw_successful_page:
        return [manual_search_fallback(ctx, source, "机搜请求失败或站点拒绝访问", attempts)]
    if saw_subject:
        return [
            machine_no_hit_record(
                ctx,
                source,
                searched_urls,
                raw_files,
                "机搜可访问并出现主体信息，但未发现需关注的风险栏目命中，或风险栏目附近显示暂无/无相关记录。",
            )
        ]
    return [
        machine_no_hit_record(
            ctx,
            source,
            searched_urls,
            raw_files,
            "机搜可访问，但搜索结果页未发现本次主体及需关注风险关键词。",
        )
    ]


def should_run_source(ctx: RunContext, source: dict[str, Any]) -> bool:
    if not source.get("enabled_by_default") and not ctx.full_local:
        return False
    if source.get("category") == "辅助核验网站" and not ctx.include_auxiliary:
        return False
    return True


def run_source(ctx: RunContext, source: dict[str, Any], client: HttpClient) -> list[dict[str, Any]]:
    source_type = source.get("type")
    try:
        if source_type == "amac_manager_api":
            return run_amac_manager_api(ctx, source, client)
        if source_type == "csrc_guest_search":
            return run_csrc_guest_search(ctx, source, client)
        if source_type == "static_index":
            return run_static_index(ctx, source, client)
        if source_type == "manual_search":
            return run_manual_search(ctx, source, client)
        if source_type == "reference_only":
            return [manual_reference(ctx, source)]
        add_error(ctx, source, f"未知来源类型: {source_type}")
        return []
    except Exception as exc:
        add_error(ctx, source, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()
        return []


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    headers = [
        "查询词",
        "来源类别",
        "来源名称",
        "命中类型",
        "标题/名称",
        "登记编号/统一社会信用代码",
        "人员/法定代表人",
        "措施/风险关键词",
        "日期",
        "是否近一年",
        "初步结论",
        "链接",
        "摘要",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            raw = row.get("raw") or {}
            writer.writerow(
                {
                    "查询词": row.get("query", ""),
                    "来源类别": row.get("source_category", ""),
                    "来源名称": row.get("source_name", ""),
                    "命中类型": row.get("match_type", ""),
                    "标题/名称": row.get("title", ""),
                    "登记编号/统一社会信用代码": raw.get("registerNo") or raw.get("orgCode") or "",
                    "人员/法定代表人": raw.get("artificialPersonName") or "",
                    "措施/风险关键词": "、".join(row.get("risk_keywords", [])),
                    "日期": row.get("date", ""),
                    "是否近一年": row.get("within_lookback", ""),
                    "初步结论": row.get("preliminary_conclusion", ""),
                    "链接": row.get("url", ""),
                    "摘要": row.get("summary", ""),
                }
            )


def write_html(path: Path, metadata: dict[str, Any], rows: list[dict[str, Any]], errors: list[dict[str, str]]) -> None:
    cards = []
    for row in rows:
        raw = row.get("raw") or {}
        extra = ""
        if row.get("match_type") == "manual_reference":
            steps = raw.get("manual_steps") or []
            sections = raw.get("target_sections") or []
            steps_html = "".join(f"<li>{html.escape(step)}</li>" for step in steps)
            sections_text = "、".join(str(item) for item in sections)
            extra = f"""
              <div class="manual">
                <strong>人工核验步骤</strong>
                <ol>{steps_html}</ol>
                <strong>重点栏目</strong>
                <p>{html.escape(sections_text or '按来源页面展示栏目复核')}</p>
              </div>
            """
        cards.append(
            f"""
            <section class="card">
              <div class="meta">{html.escape(row.get('source_category', ''))} / {html.escape(row.get('source_name', ''))}</div>
              <h2><a href="{html.escape(row.get('url', ''))}" target="_blank">{html.escape(row.get('title', ''))}</a></h2>
              <p>{html.escape(row.get('summary', ''))}</p>
              {extra}
              <dl>
                <dt>日期</dt><dd>{html.escape(row.get('date') or '未知')}</dd>
                <dt>近一年</dt><dd>{html.escape(row.get('within_lookback') or '未知')}</dd>
                <dt>风险关键词</dt><dd>{html.escape('、'.join(row.get('risk_keywords', [])) or '无自动命中')}</dd>
                <dt>初步结论</dt><dd>{html.escape(row.get('preliminary_conclusion', ''))}</dd>
              </dl>
            </section>
            """
        )
    error_items = "".join(
        f"<li>{html.escape(e.get('source_name', ''))}: {html.escape(e.get('error', ''))}</li>" for e in errors
    )
    if not error_items:
        error_items = "<li>无</li>"
    content = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>私募基金公开数据核查报告</title>
  <style>
    body {{ font-family: "Microsoft YaHei", Arial, sans-serif; margin: 32px; color: #1f2933; line-height: 1.55; }}
    header {{ border-bottom: 1px solid #d9e2ec; margin-bottom: 24px; }}
    h1 {{ font-size: 24px; margin: 0 0 8px; }}
    .sub {{ color: #52606d; margin-bottom: 18px; }}
    .card {{ border: 1px solid #d9e2ec; border-radius: 6px; padding: 16px; margin: 14px 0; }}
    .meta {{ color: #627d98; font-size: 13px; margin-bottom: 6px; }}
    h2 {{ font-size: 17px; margin: 0 0 8px; }}
    a {{ color: #0b69a3; }}
    dl {{ display: grid; grid-template-columns: 100px 1fr; gap: 4px 12px; margin: 10px 0 0; }}
    dt {{ color: #52606d; }}
    dd {{ margin: 0; }}
    .notice {{ background: #f5f7fa; border: 1px solid #d9e2ec; border-radius: 6px; padding: 12px; }}
    .manual {{ background: #fffaf0; border: 1px solid #f0d9a7; border-radius: 6px; padding: 10px 12px; margin-top: 10px; }}
    .manual ol {{ margin: 6px 0 10px 22px; padding: 0; }}
    .manual p {{ margin: 6px 0 0; }}
  </style>
</head>
<body>
  <header>
    <h1>私募基金公开数据核查报告</h1>
    <div class="sub">查询词：{html.escape(metadata['query'])}；运行时间：{html.escape(metadata['started_at'])}</div>
  </header>
  <section class="notice">
    自动抓取结果仅作候选线索。最终判断需人工打开原文，核验主体、日期、业务相关性和措施类型。
  </section>
  {''.join(cards) if cards else '<p>未发现自动命中记录。</p>'}
  <h2>抓取异常/限制</h2>
  <ul>{error_items}</ul>
</body>
</html>
"""
    path.write_text(content, encoding="utf-8")


def build_output_dir(root: Path, query: str) -> Path:
    stamp = now_local().strftime("%Y%m%d_%H%M%S")
    out = root / f"{stamp}_{safe_filename(query)}"
    out.mkdir(parents=True, exist_ok=False)
    return out


def interactive_args(args: argparse.Namespace) -> argparse.Namespace:
    if not args.query:
        args.query = input("请输入私募基金管理人名称/简称/登记编号/统一社会信用代码：").strip()
    if not args.query:
        raise SystemExit("查询词不能为空。")
    if args.prompt:
        full_local = input("是否检索 36 个地方证监局入口？耗时较长，默认否 [y/N]：").strip().lower()
        args.full_local = full_local in {"y", "yes", "是"}
    return args


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="私募基金公开数据抓取器")
    parser.add_argument("-q", "--query", help="管理人名称、简称、登记编号或统一社会信用代码")
    parser.add_argument("--config", default=str(CONFIG_PATH), help="数据源 CSV 配置")
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT), help="输出根目录")
    parser.add_argument("--max-results", type=int, default=20, help="每个来源最多保留的结果数")
    parser.add_argument("--timeout", type=int, default=25, help="单次请求超时时间（秒）")
    parser.add_argument("--delay", type=float, default=0.8, help="连续请求之间的等待秒数")
    parser.add_argument("--lookback-days", type=int, default=365, help="近一年判断窗口")
    parser.add_argument("--full-local", action="store_true", help="检索 36 个地方证监局入口")
    parser.add_argument("--no-auxiliary", action="store_true", help="不生成辅助核验网站的人工复核入口")
    parser.add_argument("--no-prompt", dest="prompt", action="store_false", help="非交互运行，不询问交互选项")
    parser.set_defaults(prompt=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = interactive_args(parse_args(argv or sys.argv[1:]))
    config = load_sources_config(Path(args.config))
    output_dir = build_output_dir(Path(args.output_root), args.query)
    started_at = now_local().isoformat(timespec="seconds")
    ctx = RunContext(
        query=args.query,
        output_dir=output_dir,
        config=config,
        max_results=max(1, args.max_results),
        timeout=max(3, args.timeout),
        delay=max(0.0, args.delay),
        full_local=args.full_local,
        include_auxiliary=not args.no_auxiliary,
        lookback_days=args.lookback_days or config.get("audit_scope", {}).get("lookback_days", 365),
        started_at=started_at,
    )
    client = HttpClient(timeout=ctx.timeout, delay=ctx.delay, output_dir=output_dir)
    selected_sources = [s for s in config.get("sources", []) if should_run_source(ctx, s)]
    all_results: list[dict[str, Any]] = []
    print(f"输出目录: {output_dir}")
    print(f"待检索来源: {len(selected_sources)} 个")
    for idx, source in enumerate(selected_sources, start=1):
        print(f"[{idx}/{len(selected_sources)}] {source.get('name')} ...")
        source_results = run_source(ctx, source, client)
        print(f"  命中 {len(source_results)} 条")
        all_results.extend(source_results)
    metadata = {
        "query": ctx.query,
        "started_at": ctx.started_at,
        "finished_at": now_local().isoformat(timespec="seconds"),
        "config_version": config.get("version", ""),
        "source_count": len(selected_sources),
        "result_count": len(all_results),
        "full_local": ctx.full_local,
        "lookback_days": ctx.lookback_days,
    }
    payload = {
        "metadata": metadata,
        "audit_scope": config.get("audit_scope", {}),
        "retention_fields": config.get("retention_fields", []),
        "results": all_results,
        "errors": ctx.errors,
    }
    write_json(output_dir / "results.json", payload)
    write_csv(output_dir / "results.csv", all_results)
    write_html(output_dir / "summary.html", metadata, all_results, ctx.errors)
    print("完成。")
    print(f"JSON: {output_dir / 'results.json'}")
    print(f"CSV : {output_dir / 'results.csv'}")
    print(f"HTML: {output_dir / 'summary.html'}")
    if ctx.errors:
        print(f"注意：{len(ctx.errors)} 个来源存在异常或需人工复核，详见 results.json / summary.html。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
