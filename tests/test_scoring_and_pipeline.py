"""5 Persona 评分、零破折号破冰钩子、过滤条件、PPE 计费与预算熔断单元测试。"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from src.main import PPE_EVENT_NAME, build_run_config, passes_filters, run_sec_form_d_pipeline
from src.models import DomainEnrichment, FormDEntryRef, FormDFiling, RelatedPerson
from src.scoring import VALID_PERSONAS, score_funding_lead, select_primary_executive
from tests.test_form_d_parser import SAMPLE_OPERATING_STARTUP_XML, SAMPLE_POOLED_FUND_XML

EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F600-\U0001F64F]",
    flags=re.UNICODE,
)


def _sample_filing(**overrides) -> FormDFiling:
    base = FormDFiling(
        cik="0001987654",
        accession_number="0001987654-26-000001",
        filing_date="2026-12-04",
        form_type="D",
        is_amendment=False,
        entity_name="Acme Bio, Inc.",
        entity_type="Corporation",
        year_of_incorporation="2023",
        industry_group_type="Biotechnology",
        state_or_country="MA",
        city="Cambridge",
        total_offering_amount=6_000_000.0,
        total_amount_sold=4_200_000.0,
        total_remaining=1_800_000.0,
        total_number_already_invested=7,
        has_non_accredited_investors=False,
        federal_exemptions=["506(b)"],
        related_persons=[
            RelatedPerson(full_name="Marcus Chen", relationships=["Director"]),
            RelatedPerson(
                full_name="Elena Vance",
                relationships=["Executive Officer", "Director"],
                title_clarification="Chief Executive Officer",
            ),
        ],
        is_operating_company=True,
    )
    for k, v in overrides.items():
        setattr(base, k, v)
    return base


def test_select_primary_executive_prefers_ceo_over_director() -> None:
    filing = _sample_filing()
    name, title = select_primary_executive(filing)
    assert name == "Elena Vance"
    assert title == "Chief Executive Officer"


@pytest.mark.parametrize("persona", sorted(VALID_PERSONAS))
def test_all_five_personas_produce_valid_score_and_clean_hook(persona: str) -> None:
    filing = _sample_filing()
    domain_info = DomainEnrichment(
        inferred_domain="acmebio.com",
        website_url="https://acmebio.com",
        domain_verified=True,
        email_provider="Google Workspace",
        has_mx=True,
        has_spf=True,
        has_dmarc=True,
    )
    result = score_funding_lead(filing, domain_info, persona=persona)
    assert result.target_persona == persona
    assert 0 <= result.lead_score <= 100
    assert result.lead_score >= 75
    assert result.lead_tier in {
        "A - Hot Funded Lead",
        "B - Strong Funded Lead",
        "C - Emerging Lead",
        "D - Early / Small Filing",
    }
    assert result.primary_executive_name == "Elena Vance"
    assert "Acme Bio, Inc." in result.outreach_hook
    assert "$4.2M" in result.outreach_hook
    assert "2026-12-04" in result.outreach_hook
    # 严格零长破折号、零短破折号、零 emoji
    assert "\u2014" not in result.outreach_hook
    assert "\u2013" not in result.outreach_hook
    assert EMOJI_RE.search(result.outreach_hook) is None


def test_filters_enforce_amount_industry_state_and_fund_exclusion() -> None:
    config = build_run_config(
        {
            "excludeFundsAndSpvs": True,
            "minAmountSoldUsd": 1_000_000,
            "industryGroups": ["Biotechnology", "Technology"],
            "states": ["MA", "CA"],
        }
    )

    ok, reason = passes_filters(_sample_filing(), config)
    assert ok is True and reason is None

    ok_low, reason_low = passes_filters(_sample_filing(total_amount_sold=500_000.0), config)
    assert ok_low is False and reason_low == "below_min_amount_sold"

    ok_ind, reason_ind = passes_filters(_sample_filing(industry_group_type="Agriculture"), config)
    assert ok_ind is False and reason_ind == "industry_mismatch"

    ok_state, reason_state = passes_filters(_sample_filing(state_or_country="TX"), config)
    assert ok_state is False and reason_state == "state_mismatch"

    ok_fund, reason_fund = passes_filters(
        _sample_filing(is_operating_company=False, exclusion_reason="fund_industry:Pooled Investment Fund"),
        config,
    )
    assert ok_fund is False and reason_fund is not None and reason_fund.startswith("excluded_fund_or_spv")


def test_pipeline_charges_only_qualified_operating_companies() -> None:
    refs = [
        FormDEntryRef(
            cik="0002166815",
            accession_number="0002166815-26-000001",
            form_type="D",
            entity_name="Astia Venture Fund II, LP",
            filing_date="2026-12-04",
            index_url="https://www.sec.gov/Archives/edgar/data/2166815/000216681526000001/index.htm",
            primary_xml_url="https://www.sec.gov/Archives/edgar/data/2166815/000216681526000001/primary_doc.xml",
        ),
        FormDEntryRef(
            cik="0001987654",
            accession_number="0001987654-26-000001",
            form_type="D",
            entity_name="Acme Bio, Inc.",
            filing_date="2026-12-04",
            index_url="https://www.sec.gov/Archives/edgar/data/1987654/000198765426000001/index.htm",
            primary_xml_url="https://www.sec.gov/Archives/edgar/data/1987654/000198765426000001/primary_doc.xml",
        ),
    ]

    mock_sec = AsyncMock()
    mock_sec.fetch_recent_form_d_refs.return_value = refs
    # 第一条 Astia Venture Fund II, LP 会被零网络开销预筛直接跳过，因此只下载第二条的 XML
    mock_sec.fetch_primary_xml.side_effect = [
        (SAMPLE_OPERATING_STARTUP_XML, refs[1].primary_xml_url),
    ]

    mock_dns = AsyncMock()
    mock_dns.enrich_company.return_value = DomainEnrichment(
        inferred_domain="acmebio.com",
        website_url="https://acmebio.com",
        domain_verified=True,
        email_provider="Google Workspace",
        has_mx=True,
        has_spf=True,
        has_dmarc=True,
    )

    pushed_items: list[dict] = []
    charged_events: list[str | None] = []

    async def fake_push_data(item, *, charged_event_name=None):
        pushed_items.append(item)
        charged_events.append(charged_event_name)
        return SimpleNamespace(event_charge_limit_reached=False)

    async def _run() -> dict:
        with (
            patch("src.main.Actor.push_data", side_effect=fake_push_data),
            patch("src.main.Actor.set_value", new_callable=AsyncMock) as mock_set_value,
        ):
            res = await run_sec_form_d_pipeline(
                {"maxFilings": 5, "excludeFundsAndSpvs": True, "targetPersona": "b2b_saas_sales"},
                sec_client=mock_sec,
                dns_enricher=mock_dns,
            )
            mock_set_value.assert_awaited_once()
            return res

    stats = asyncio.run(_run())

    assert stats["scannedEntriesCount"] == 2
    assert stats["excludedFundsAndSpvsCount"] == 1
    assert stats["pushedCount"] == 1
    assert stats["verifiedDomainsCount"] == 1
    assert stats["chargeLimitReached"] is False
    assert len(pushed_items) == 1
    assert pushed_items[0]["entityName"] == "Acme Bio, Inc."
    assert pushed_items[0]["primaryExecutiveName"] == "Elena M Vance"
    assert charged_events == [PPE_EVENT_NAME]


def test_pipeline_stops_gracefully_on_ppe_budget_limit() -> None:
    refs = [
        FormDEntryRef(
            cik=f"000198765{i}",
            accession_number=f"000198765{i}-26-000001",
            form_type="D",
            entity_name=f"Acme Bio {i}, Inc.",
            filing_date="2026-12-04",
            index_url=f"https://www.sec.gov/Archives/edgar/data/{i}/index.htm",
            primary_xml_url=f"https://www.sec.gov/Archives/edgar/data/{i}/primary_doc.xml",
        )
        for i in range(3)
    ]

    mock_sec = AsyncMock()
    mock_sec.fetch_recent_form_d_refs.return_value = refs
    mock_sec.fetch_primary_xml.side_effect = [
        (SAMPLE_OPERATING_STARTUP_XML, r.primary_xml_url) for r in refs
    ]

    mock_dns = AsyncMock()
    mock_dns.enrich_company.return_value = DomainEnrichment()

    push_calls = {"count": 0}

    async def fake_push_limit(item, *, charged_event_name=None):
        push_calls["count"] += 1
        return SimpleNamespace(event_charge_limit_reached=True)

    async def _run() -> dict:
        with (
            patch("src.main.Actor.push_data", side_effect=fake_push_limit),
            patch("src.main.Actor.set_value", new_callable=AsyncMock),
        ):
            return await run_sec_form_d_pipeline(
                {"maxFilings": 5, "enableDomainEnrichment": False},
                sec_client=mock_sec,
                dns_enricher=mock_dns,
            )

    stats = asyncio.run(_run())

    assert push_calls["count"] == 1
    assert stats["pushedCount"] == 1
    assert stats["chargeLimitReached"] is True
