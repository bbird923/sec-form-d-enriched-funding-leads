"""美国 SEC EDGAR 官方免费 API 客户端：合规 User-Agent、优雅限速 (<= 6 req/s) 与 XML 拉取。"""

from __future__ import annotations

import asyncio
import re
import time
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

import httpx
from bs4 import BeautifulSoup

from .models import FormDEntryRef

DEFAULT_SEC_USER_AGENT = "SecFormDEnricher/1.0 (contact: support@apify-research.dev)"
SEC_BROWSE_EDGAR_URL = "https://www.sec.gov/cgi-bin/browse-edgar"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}

# 匹配 Atom 标题格式，例如: "D - Acme Bio Inc. (0001999999) (Filer)"
ATOM_TITLE_RE = re.compile(
    r"^(?P<form>D(?:/A)?)\s*-\s*(?P<name>.+?)\s*\((?P<cik>\d+)\)",
    re.IGNORECASE,
)
# 从索引链接提取 accession number，例如 .../000216668726000001/0002166687-26-000001-index.htm
ACCESSION_RE = re.compile(r"(\d{10}-\d{2}-\d{6})")


class AsyncRateLimiter:
    """优雅异步速率限制器，确保对 SEC EDGAR 的请求严格不超过 max_rps (<= 6 req/s)。"""

    def __init__(self, max_rps: float = 5.0) -> None:
        safe_rps = max(0.5, min(6.0, float(max_rps)))
        self._min_interval = 1.0 / safe_rps
        self._lock = asyncio.Lock()
        self._last_request_at = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_request_at
            if elapsed < self._min_interval:
                await asyncio.sleep(self._min_interval - elapsed)
            self._last_request_at = time.monotonic()


def parse_atom_feed_entries(
    atom_xml: str,
    allowed_form_types: tuple[str, ...] = ("D", "D/A"),
) -> list[FormDEntryRef]:
    """
    解析 SEC browse-edgar Atom Feed，严格过滤仅保留允许的 Form D / D/A 条目。
    注意：SEC 的 type=D 参数是前缀匹配，会混入 DEF 14A 等表单，必须严格按 category/title 剔除。
    """
    allowed = {ft.strip().upper() for ft in allowed_form_types if ft.strip()}
    if not allowed:
        allowed = {"D", "D/A"}

    root = ET.fromstring(atom_xml)
    entries: list[FormDEntryRef] = []

    for entry in root.findall("atom:entry", ATOM_NS):
        category_el = entry.find("atom:category", ATOM_NS)
        category_term = (category_el.attrib.get("term", "") if category_el is not None else "").strip().upper()
        title = (entry.findtext("atom:title", "", ATOM_NS) or "").strip()

        match = ATOM_TITLE_RE.match(title)
        form_type = category_term or (match.group("form").upper() if match else "")
        if form_type not in allowed:
            continue

        link_el = entry.find("atom:link", ATOM_NS)
        index_url = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
        if not index_url:
            continue

        # 提取 accession number
        entry_id = (entry.findtext("atom:id", "", ATOM_NS) or "").strip()
        acc_match = ACCESSION_RE.search(index_url) or ACCESSION_RE.search(entry_id)
        accession_number = acc_match.group(1) if acc_match else ""

        entity_name = match.group("name").strip() if match else title
        cik_raw = match.group("cik") if match else ""
        cik = cik_raw.zfill(10) if cik_raw.isdigit() else cik_raw

        updated = (entry.findtext("atom:updated", "", ATOM_NS) or "").strip()
        filing_date = updated[:10] if len(updated) >= 10 else ""

        base_dir = index_url.rsplit("/", 1)[0]
        primary_xml_url = f"{base_dir}/primary_doc.xml"

        entries.append(
            FormDEntryRef(
                cik=cik,
                accession_number=accession_number,
                form_type=form_type,
                entity_name=entity_name,
                filing_date=filing_date,
                index_url=index_url,
                primary_xml_url=primary_xml_url,
            )
        )

    return entries


class SecEdgarClient:
    """遵守 SEC EDGAR Fair-Access 规范的轻量异步客户端。"""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        user_agent: str = DEFAULT_SEC_USER_AGENT,
        max_rps: float = 5.0,
        timeout_secs: float = 15.0,
    ) -> None:
        self._client = client
        cleaned_ua = user_agent.strip() or DEFAULT_SEC_USER_AGENT
        self._headers = {
            "User-Agent": cleaned_ua,
            "Accept": "application/xml, application/atom+xml, text/xml, text/html;q=0.8, */*;q=0.5",
            "Accept-Encoding": "gzip, deflate",
        }
        self._limiter = AsyncRateLimiter(max_rps=max_rps)
        self._timeout = timeout_secs

    async def _get_with_retry(self, url: str, params: dict[str, str] | None = None) -> httpx.Response:
        """带速率限制和 429/5xx 指数退避重试的 SEC GET 请求。"""
        backoff = 0.8
        last_exc: Exception | None = None

        for attempt in range(3):
            await self._limiter.acquire()
            try:
                response = await self._client.get(
                    url,
                    params=params,
                    headers=self._headers,
                    timeout=self._timeout,
                    follow_redirects=True,
                )
                if response.status_code in {429, 500, 502, 503, 504}:
                    if attempt < 2:
                        await asyncio.sleep(backoff * (attempt + 1))
                        continue
                return response
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(backoff * (attempt + 1))
                    continue
                raise

        if last_exc:
            raise last_exc
        raise RuntimeError(f"SEC request failed unexpectedly for {url}")

    async def fetch_recent_form_d_refs(
        self,
        *,
        max_scan_count: int = 60,
        form_types: tuple[str, ...] = ("D", "D/A"),
    ) -> list[FormDEntryRef]:
        """分页拉取最新 SEC EDGAR Form D / D/A 申报索引列表并按 accessionNumber 去重。"""
        collected: list[FormDEntryRef] = []
        seen_keys: set[str] = set()
        page_size = 100
        start = 0
        max_pages = max(1, min(6, (max_scan_count // 25) + 2))

        for _ in range(max_pages):
            if len(collected) >= max_scan_count:
                break

            params = {
                "action": "getcurrent",
                "type": "D",
                "owner": "include",
                "count": str(page_size),
                "start": str(start),
                "output": "atom",
            }
            resp = await self._get_with_retry(SEC_BROWSE_EDGAR_URL, params=params)
            if resp.status_code != 200 or not resp.text:
                break

            page_entries = parse_atom_feed_entries(resp.text, allowed_form_types=form_types)
            if not page_entries and "<entry>" not in resp.text:
                break

            for ref in page_entries:
                dedup_key = ref.accession_number or ref.primary_xml_url
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)
                collected.append(ref)
                if len(collected) >= max_scan_count:
                    break

            start += page_size

        return collected

    async def fetch_primary_xml(self, entry: FormDEntryRef) -> tuple[str | None, str]:
        """
        下载单条 Form D 的官方 primary_doc.xml。
        若极少数申报文件名非 primary_doc.xml，自动回退解析 index 页面查找真实 XML 链接。
        """
        resp = await self._get_with_retry(entry.primary_xml_url)
        if resp.status_code == 200 and "<edgarSubmission" in resp.text:
            return resp.text, entry.primary_xml_url

        # 回退逻辑：解析申报目录页寻找真正的 Form D XML 文档
        if entry.index_url:
            idx_resp = await self._get_with_retry(entry.index_url)
            if idx_resp.status_code == 200 and idx_resp.text:
                soup = BeautifulSoup(idx_resp.text, "lxml")
                for anchor in soup.find_all("a", href=True):
                    href = str(anchor["href"]).strip()
                    lower = href.lower()
                    if lower.endswith(".xml") and "xslformdx" not in lower:
                        candidate_url = urljoin("https://www.sec.gov", href)
                        xml_resp = await self._get_with_retry(candidate_url)
                        if xml_resp.status_code == 200 and "<edgarSubmission" in xml_resp.text:
                            return xml_resp.text, candidate_url

        return None, entry.primary_xml_url
