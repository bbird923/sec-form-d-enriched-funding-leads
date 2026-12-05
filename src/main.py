"""Apify Actor 主入口：SEC Form D 实时拉取、实体创业公司过滤、DNS 富化与 Pay-Per-Event (filing-enriched) 精准计费。"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from apify import Actor

from .domain_enricher import DomainDnsEnricher
from .form_d_parser import is_obvious_fund_or_spv_name, parse_form_d_xml
from .models import DomainEnrichment, EnrichedFundingLead, FormDEntryRef, FormDFiling, RunConfig
from .scoring import VALID_PERSONAS, score_funding_lead
from .sec_client import DEFAULT_SEC_USER_AGENT, SecEdgarClient

PPE_EVENT_NAME = "filing-enriched"


def _normalize_str_list(raw: Any, *, upper: bool = False) -> tuple[str, ...]:
    items: list[str] = []
    if isinstance(raw, str):
        raw_iter = raw.replace(",", "\n").splitlines()
    elif isinstance(raw, list):
        raw_iter = [str(x) for x in raw]
    else:
        raw_iter = []

    for val in raw_iter:
        cleaned = val.strip()
        if not cleaned:
            continue
        items.append(cleaned.upper() if upper else cleaned)
    return tuple(dict.fromkeys(items))


def build_run_config(actor_input: dict[str, Any]) -> RunConfig:
    """将用户输入清洗并约束到安全运行边界内。"""
    max_filings = int(actor_input.get("maxFilings") or 5)
    max_filings = max(1, min(200, max_filings))

    raw_form_types = _normalize_str_list(actor_input.get("formTypes"), upper=True)
    valid_form_types = tuple(ft for ft in raw_form_types if ft in {"D", "D/A"})
    if not valid_form_types:
        valid_form_types = ("D", "D/A")

    exclude_funds = bool(actor_input.get("excludeFundsAndSpvs", True))

    default_scan = max(35, max_filings * (6 if exclude_funds else 2))
    max_scan_count = int(actor_input.get("maxScanCount") or default_scan)
    max_scan_count = max(max_filings, min(400, max_scan_count))

    min_amount_sold = max(0, int(actor_input.get("minAmountSoldUsd") or 0))
    industry_groups = _normalize_str_list(actor_input.get("industryGroups"), upper=False)
    states = _normalize_str_list(actor_input.get("states"), upper=True)

    persona = str(actor_input.get("targetPersona") or "b2b_saas_sales").strip()
    if persona not in VALID_PERSONAS:
        persona = "b2b_saas_sales"

    max_concurrency = int(actor_input.get("maxConcurrency") or 4)
    max_concurrency = max(1, min(6, max_concurrency))

    user_agent = str(actor_input.get("userAgent") or "").strip() or DEFAULT_SEC_USER_AGENT

    return RunConfig(
        max_filings=max_filings,
        form_types=valid_form_types,
        exclude_funds_and_spvs=exclude_funds,
        max_scan_count=max_scan_count,
        min_amount_sold_usd=min_amount_sold,
        industry_groups=industry_groups,
        states=states,
        target_persona=persona,
        enable_domain_enrichment=bool(actor_input.get("enableDomainEnrichment", True)),
        max_concurrency=max_concurrency,
        user_agent=user_agent,
    )


def passes_filters(filing: FormDFiling, config: RunConfig) -> tuple[bool, str | None]:
    """检查解析后的 Form D 申报是否满足用户的实体公司、金额、行业与州过滤条件。"""
    if config.exclude_funds_and_spvs and not filing.is_operating_company:
        return False, f"excluded_fund_or_spv:{filing.exclusion_reason or 'shell'}"

    if config.min_amount_sold_usd > 0:
        sold = filing.total_amount_sold or 0.0
        if sold < config.min_amount_sold_usd:
            return False, "below_min_amount_sold"

    if config.industry_groups:
        ind_lower = filing.industry_group_type.lower()
        if not any(target.lower() in ind_lower for target in config.industry_groups):
            return False, "industry_mismatch"

    if config.states:
        if filing.state_or_country.upper() not in config.states:
            return False, "state_mismatch"

    return True, None


async def run_sec_form_d_pipeline(
    actor_input: dict[str, Any],
    *,
    sec_client: SecEdgarClient | None = None,
    dns_enricher: DomainDnsEnricher | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """执行 SEC EDGAR Form D 拉取、解析、实体过滤、富化评分与 PPE 计费主流程。"""
    started_at = time.monotonic()
    config = build_run_config(actor_input)

    Actor.log.info(
        f"Starting SEC EDGAR Form D Enricher [maxFilings={config.max_filings}, "
        f"excludeFundsAndSpvs={config.exclude_funds_and_spvs}, "
        f"minAmountSoldUsd={config.min_amount_sold_usd}, persona={config.target_persona}]."
    )

    owns_http = http_client is None and sec_client is None
    if sec_client is None:
        if http_client is None:
            http_client = httpx.AsyncClient(
                limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
                http2=True,
                verify=True,
            )
        sec_client = SecEdgarClient(
            client=http_client,
            user_agent=config.user_agent,
            max_rps=6.0,
            timeout_secs=15.0,
        )

    domain_checker = dns_enricher or DomainDnsEnricher(timeout_secs=1.5)

    stats: dict[str, Any] = {
        "scannedEntriesCount": 0,
        "xmlParsedCount": 0,
        "xmlFailedCount": 0,
        "excludedFundsAndSpvsCount": 0,
        "filteredOutByCriteriaCount": 0,
        "pushedCount": 0,
        "verifiedDomainsCount": 0,
        "totalAmountSoldMatchedUsd": 0.0,
        "chargeLimitReached": False,
    }

    try:
        refs: list[FormDEntryRef] = await sec_client.fetch_recent_form_d_refs(
            max_scan_count=config.max_scan_count,
            form_types=config.form_types,
        )
        Actor.log.info(f"Discovered {len(refs)} recent Form D/D-A candidate filings from SEC EDGAR.")

        # 零网络开销预筛：先跳过名称明显为基金/SPV/LP 的申报，避免白白下载 XML 拖慢速度
        candidate_refs: list[FormDEntryRef] = []
        for ref in refs:
            if config.exclude_funds_and_spvs and is_obvious_fund_or_spv_name(ref.entity_name):
                stats["scannedEntriesCount"] += 1
                stats["excludedFundsAndSpvsCount"] += 1
                continue
            candidate_refs.append(ref)

        # 按小批次并发拉取 XML，确保凑够 maxFilings 后立刻停止，避免浪费 SEC 请求与耗时
        batch_size = max(config.max_concurrency, 6)
        stop_early = False

        for offset in range(0, len(candidate_refs), batch_size):
            if stop_early or stats["pushedCount"] >= config.max_filings:
                break

            batch = candidate_refs[offset : offset + batch_size]

            async def _fetch_and_parse(ref: FormDEntryRef) -> FormDFiling | None:
                xml_text, resolved_xml_url = await sec_client.fetch_primary_xml(ref)
                if not xml_text:
                    return None
                return parse_form_d_xml(
                    xml_text,
                    accession_number=ref.accession_number,
                    filing_date=ref.filing_date,
                    sec_filing_url=ref.index_url,
                    primary_xml_url=resolved_xml_url,
                )

            parsed_results = await asyncio.gather(
                *(_fetch_and_parse(r) for r in batch),
                return_exceptions=True,
            )

            qualified_filings: list[FormDFiling] = []
            for item in parsed_results:
                stats["scannedEntriesCount"] += 1
                if isinstance(item, Exception) or item is None:
                    stats["xmlFailedCount"] += 1
                    continue

                stats["xmlParsedCount"] += 1
                ok, reason = passes_filters(item, config)
                if not ok:
                    if reason and reason.startswith("excluded_fund_or_spv"):
                        stats["excludedFundsAndSpvsCount"] += 1
                    else:
                        stats["filteredOutByCriteriaCount"] += 1
                    continue

                remaining_slots = config.max_filings - stats["pushedCount"] - len(qualified_filings)
                if remaining_slots > 0:
                    qualified_filings.append(item)

            if not qualified_filings:
                continue

            # 仅对真正通过过滤的实体创业公司执行可选 DNS 富化（并发极速完成）
            if config.enable_domain_enrichment:
                domain_infos = await asyncio.gather(
                    *(
                        domain_checker.enrich_company(
                            f.entity_name,
                            industry_group=f.industry_group_type,
                        )
                        for f in qualified_filings
                    )
                )
            else:
                domain_infos = [DomainEnrichment() for _ in qualified_filings]

            for filing, domain_info in zip(qualified_filings, domain_infos):
                if stats["pushedCount"] >= config.max_filings:
                    stop_early = True
                    break

                scoring = score_funding_lead(
                    filing,
                    domain_info,
                    persona=config.target_persona,
                )
                lead = EnrichedFundingLead(
                    filing=filing,
                    domain_info=domain_info,
                    scoring=scoring,
                )
                dataset_item = lead.to_dataset_item()

                # 仅对通过全部过滤并真正写入数据集的记录按 filing-enriched 计费
                charge_result = await Actor.push_data(
                    dataset_item,
                    charged_event_name=PPE_EVENT_NAME,
                )
                stats["pushedCount"] += 1
                if domain_info.domain_verified:
                    stats["verifiedDomainsCount"] += 1
                if filing.total_amount_sold:
                    stats["totalAmountSoldMatchedUsd"] += filing.total_amount_sold

                if getattr(charge_result, "event_charge_limit_reached", False):
                    stats["chargeLimitReached"] = True
                    stop_early = True
                    Actor.log.info(
                        "User spending limit (maxTotalChargeUsd) reached. Stopping gracefully."
                    )
                    break

    finally:
        if owns_http and http_client is not None:
            await http_client.aclose()

    stats["totalAmountSoldMatchedUsd"] = round(stats["totalAmountSoldMatchedUsd"], 2)
    stats["durationSecs"] = round(time.monotonic() - started_at, 2)
    await Actor.set_value("SUMMARY", stats)

    Actor.log.info(
        f"SEC Form D enrichment finished in {stats['durationSecs']}s: "
        f"scanned={stats['scannedEntriesCount']}, parsed={stats['xmlParsedCount']}, "
        f"excludedFunds={stats['excludedFundsAndSpvsCount']}, pushed={stats['pushedCount']}, "
        f"verifiedDomains={stats['verifiedDomainsCount']}."
    )
    return stats


async def main() -> None:
    """Apify Actor 标准异步生命周期入口。"""
    async with Actor:
        actor_input = await Actor.get_input() or {}
        await run_sec_form_d_pipeline(actor_input)
