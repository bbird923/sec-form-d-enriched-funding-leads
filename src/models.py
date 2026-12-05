"""SEC Form D 申报、实体过滤、域名富化与 B2B 评分核心数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(slots=True)
class FormDEntryRef:
    """SEC EDGAR Atom Feed 中提取的单条 Form D / D/A 申报索引引用。"""

    cik: str
    accession_number: str
    form_type: str
    entity_name: str
    filing_date: str
    index_url: str
    primary_xml_url: str


@dataclass(slots=True)
class RelatedPerson:
    """Form D XML 中披露的高管、创始人或董事成员信息。"""

    full_name: str
    relationships: list[str] = field(default_factory=list)
    title_clarification: str = ""
    city: str = ""
    state_or_country: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "fullName": self.full_name,
            "relationships": list(self.relationships),
            "titleClarification": self.title_clarification,
            "city": self.city,
            "stateOrCountry": self.state_or_country,
        }


@dataclass(slots=True)
class FormDFiling:
    """从官方 primary_doc.xml 解析出的完整 Form D 结构化数据。"""

    cik: str
    accession_number: str
    filing_date: str
    form_type: str
    is_amendment: bool
    entity_name: str
    entity_type: str = ""
    year_of_incorporation: str | None = None
    industry_group_type: str = ""
    industry_sub_group: str = ""
    investment_fund_type: str = ""
    state_or_country: str = ""
    city: str = ""
    zip_code: str = ""
    phone_number: str = ""
    total_offering_amount: float | None = None
    total_amount_sold: float | None = None
    total_remaining: float | None = None
    is_indefinite_offering: bool = False
    minimum_investment_accepted: float | None = None
    total_number_already_invested: int | None = None
    has_non_accredited_investors: bool | None = None
    federal_exemptions: list[str] = field(default_factory=list)
    date_of_first_sale: str | None = None
    related_persons: list[RelatedPerson] = field(default_factory=list)
    signer_name: str = ""
    signer_title: str = ""
    sec_filing_url: str = ""
    primary_xml_url: str = ""
    is_operating_company: bool = True
    exclusion_reason: str | None = None


@dataclass(slots=True)
class DomainEnrichment:
    """基于公司名推导与 DNS MX/SPF/DMARC 验证的企业域名富化结果。"""

    inferred_domain: str = ""
    website_url: str = ""
    domain_verified: bool = False
    email_provider: str = ""
    has_mx: bool | None = None
    has_spf: bool | None = None
    has_dmarc: bool | None = None


@dataclass(slots=True)
class ScoringResult:
    """Persona 定制的 0-100 线索评分、高管扁平字段与纯事实破冰钩子。"""

    target_persona: str
    lead_score: int
    lead_tier: str
    scoring_signals: list[str]
    primary_executive_name: str
    primary_executive_title: str
    outreach_hook: str


@dataclass(slots=True)
class RunConfig:
    """Actor 运行时清洗后的安全配置边界。"""

    max_filings: int = 5
    form_types: tuple[str, ...] = ("D", "D/A")
    exclude_funds_and_spvs: bool = True
    max_scan_count: int = 60
    min_amount_sold_usd: int = 0
    industry_groups: tuple[str, ...] = ()
    states: tuple[str, ...] = ()
    target_persona: str = "b2b_saas_sales"
    enable_domain_enrichment: bool = True
    max_concurrency: int = 4
    user_agent: str = "SecFormDEnricher/1.0 (contact: support@apify-research.dev)"


@dataclass(slots=True)
class EnrichedFundingLead:
    """最终推送至 Apify Dataset 的扁平化融资线索对象。"""

    filing: FormDFiling
    domain_info: DomainEnrichment
    scoring: ScoringResult
    enriched_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    )

    def to_dataset_item(self) -> dict[str, Any]:
        f = self.filing
        d = self.domain_info
        s = self.scoring

        percent_sold: float | None = None
        if (
            f.total_offering_amount is not None
            and f.total_offering_amount > 0
            and f.total_amount_sold is not None
        ):
            percent_sold = round(min(100.0, (f.total_amount_sold / f.total_offering_amount) * 100.0), 1)

        return {
            "cik": f.cik,
            "accessionNumber": f.accession_number,
            "filingDate": f.filing_date,
            "formType": f.form_type,
            "isAmendment": f.is_amendment,
            "entityName": f.entity_name,
            "entityType": f.entity_type,
            "yearOfIncorporation": f.year_of_incorporation,
            "industryGroupType": f.industry_group_type,
            "industrySubGroup": f.industry_sub_group,
            "isOperatingCompany": f.is_operating_company,
            "stateOrCountry": f.state_or_country,
            "city": f.city,
            "zipCode": f.zip_code,
            "phoneNumber": f.phone_number,
            "totalOfferingAmount": f.total_offering_amount,
            "totalAmountSold": f.total_amount_sold,
            "totalRemaining": f.total_remaining,
            "isIndefiniteOffering": f.is_indefinite_offering,
            "percentSold": percent_sold,
            "minimumInvestmentAccepted": f.minimum_investment_accepted,
            "totalNumberAlreadyInvested": f.total_number_already_invested,
            "hasNonAccreditedInvestors": f.has_non_accredited_investors,
            "federalExemptions": list(f.federal_exemptions),
            "dateOfFirstSale": f.date_of_first_sale,
            "primaryExecutiveName": s.primary_executive_name,
            "primaryExecutiveTitle": s.primary_executive_title,
            "relatedPersonsCount": len(f.related_persons),
            "relatedPersons": [p.to_dict() for p in f.related_persons],
            "inferredDomain": d.inferred_domain,
            "websiteUrl": d.website_url,
            "domainVerified": d.domain_verified,
            "emailProvider": d.email_provider,
            "hasMx": d.has_mx,
            "hasSpf": d.has_spf,
            "hasDmarc": d.has_dmarc,
            "targetPersona": s.target_persona,
            "leadScore": s.lead_score,
            "leadTier": s.lead_tier,
            "scoringSignals": list(s.scoring_signals),
            "outreachHook": s.outreach_hook,
            "secFilingUrl": f.sec_filing_url,
            "primaryXmlUrl": f.primary_xml_url,
            "enrichedAt": self.enriched_at,
        }
