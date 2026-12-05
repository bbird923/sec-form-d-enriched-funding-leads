"""SEC EDGAR Atom Feed 解析、礼仪限速、XML 回退下载与 DNS 域名富化单元测试。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from src.domain_enricher import DomainDnsEnricher, classify_email_provider, infer_candidate_domains
from src.models import FormDEntryRef
from src.sec_client import AsyncRateLimiter, SecEdgarClient, parse_atom_feed_entries

SAMPLE_ATOM_FEED = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Latest Filings - Thu, 04 Dec 2026</title>
  <entry>
    <title>DEF 14A - XWELL, Inc. (0001410428) (Filer)</title>
    <link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1410428/000110465926134867/0001104659-26-134867-index.htm"/>
    <updated>2026-12-04T17:38:12-05:00</updated>
    <category scheme="https://www.sec.gov/" label="form type" term="DEF 14A"/>
    <id>urn:tag:sec.gov,2008:accession-number=0001104659-26-134867</id>
  </entry>
  <entry>
    <title>D - Acme Bio, Inc. (0001987654) (Filer)</title>
    <link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1987654/000198765426000001/0001987654-26-000001-index.htm"/>
    <updated>2026-12-04T17:30:45-05:00</updated>
    <category scheme="https://www.sec.gov/" label="form type" term="D"/>
    <id>urn:tag:sec.gov,2008:accession-number=0001987654-26-000001</id>
  </entry>
  <entry>
    <title>D/A - Nova Robotics Corp. (0001234567) (Filer)</title>
    <link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1234567/000123456726000002/0001234567-26-000002-index.htm"/>
    <updated>2026-12-04T17:22:33-05:00</updated>
    <category scheme="https://www.sec.gov/" label="form type" term="D/A"/>
    <id>urn:tag:sec.gov,2008:accession-number=0001234567-26-000002</id>
  </entry>
</feed>
"""


def test_parse_atom_feed_strips_def14a_and_keeps_form_d() -> None:
    entries = parse_atom_feed_entries(SAMPLE_ATOM_FEED, allowed_form_types=("D", "D/A"))
    assert len(entries) == 2
    assert entries[0].form_type == "D"
    assert entries[0].entity_name == "Acme Bio, Inc."
    assert entries[0].cik == "0001987654"
    assert entries[0].accession_number == "0001987654-26-000001"
    assert entries[0].filing_date == "2026-12-04"
    assert entries[0].primary_xml_url.endswith("/primary_doc.xml")
    assert entries[1].form_type == "D/A"


def test_parse_atom_feed_only_initial_form_d() -> None:
    entries = parse_atom_feed_entries(SAMPLE_ATOM_FEED, allowed_form_types=("D",))
    assert len(entries) == 1
    assert entries[0].form_type == "D"


def test_sec_client_sends_compliant_user_agent_and_retries_429() -> None:
    calls = {"count": 0, "ua": ""}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        calls["ua"] = request.headers.get("User-Agent", "")
        if calls["count"] == 1:
            return httpx.Response(429, text="Rate limited")
        return httpx.Response(200, text="<edgarSubmission><submissionType>D</submissionType></edgarSubmission>")

    async def _run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            sec = SecEdgarClient(
                http_client,
                user_agent="TestSecResearch/1.0 (contact: qa@example.com)",
                max_rps=6.0,
            )
            ref = FormDEntryRef(
                cik="0001987654",
                accession_number="0001987654-26-000001",
                form_type="D",
                entity_name="Acme Bio, Inc.",
                filing_date="2026-12-04",
                index_url="https://www.sec.gov/Archives/edgar/data/1987654/000198765426000001/index.htm",
                primary_xml_url="https://www.sec.gov/Archives/edgar/data/1987654/000198765426000001/primary_doc.xml",
            )
            xml_text, resolved_url = await sec.fetch_primary_xml(ref)
            assert calls["count"] == 2
            assert "TestSecResearch/1.0" in calls["ua"]
            assert xml_text is not None and "<edgarSubmission>" in xml_text
            assert resolved_url == ref.primary_xml_url

    asyncio.run(_run())


def test_sec_client_falls_back_to_index_html_when_primary_xml_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("primary_doc.xml"):
            return httpx.Response(404, text="Not Found")
        if url.endswith("index.htm"):
            return httpx.Response(
                200,
                text='<html><body><a href="/Archives/edgar/data/1/acc/formd_custom.xml">XML</a></body></html>',
            )
        if url.endswith("formd_custom.xml"):
            return httpx.Response(200, text="<edgarSubmission><submissionType>D</submissionType></edgarSubmission>")
        return httpx.Response(404)

    async def _run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            sec = SecEdgarClient(http_client, max_rps=6.0)
            ref = FormDEntryRef(
                cik="0000000001",
                accession_number="0000000001-26-000001",
                form_type="D",
                entity_name="Fallback Inc.",
                filing_date="2026-12-04",
                index_url="https://www.sec.gov/Archives/edgar/data/1/acc/index.htm",
                primary_xml_url="https://www.sec.gov/Archives/edgar/data/1/acc/primary_doc.xml",
            )
            xml_text, resolved_url = await sec.fetch_primary_xml(ref)
            assert xml_text is not None
            assert resolved_url.endswith("/formd_custom.xml")

    asyncio.run(_run())


def test_rate_limiter_clamps_max_rps_to_sec_ceiling() -> None:
    limiter = AsyncRateLimiter(max_rps=50.0)
    assert limiter._min_interval >= (1.0 / 6.0) - 1e-6
    asyncio.run(limiter.acquire())


def test_infer_candidate_domains_strips_legal_suffixes() -> None:
    tech_domains = infer_candidate_domains("Acme Bio, Inc.", "Biotechnology")
    assert tech_domains[0] == "acmebio.com"
    assert "acmebio.ai" in tech_domains

    robotics_domains = infer_candidate_domains("Nova Robotics Corp.", "Technology")
    assert "novarobotics.com" in robotics_domains
    assert "nova.com" in robotics_domains


def test_classify_email_provider_and_rejects_parked_mx() -> None:
    assert classify_email_provider(["aspmx.l.google.com", "alt1.aspmx.l.google.com"]) == "Google Workspace"
    assert classify_email_provider(["acme-com.mail.protection.outlook.com"]) == "Microsoft 365"
    assert classify_email_provider(["mxa-00123.gslb.pphosted.com"]) == "Proofpoint"
    assert classify_email_provider(["mail.sedoparking.com"]) == ""


def test_domain_dns_enricher_verifies_mx_spf_dmarc() -> None:
    enricher = DomainDnsEnricher(timeout_secs=1.0)
    enricher._query_mx = AsyncMock(side_effect=[["aspmx.l.google.com"], [], []])  # type: ignore[method-assign]
    enricher._query_txt = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            ["v=spf1 include:_spf.google.com ~all"],
            ["v=DMARC1; p=reject; rua=mailto:dmarc@acmebio.com"],
        ]
    )
    info = asyncio.run(enricher.enrich_company("Acme Bio, Inc.", industry_group="Biotechnology"))
    assert info.domain_verified is True
    assert info.inferred_domain == "acmebio.com"
    assert info.website_url == "https://acmebio.com"
    assert info.email_provider == "Google Workspace"
    assert info.has_mx is True
    assert info.has_spf is True
    assert info.has_dmarc is True
