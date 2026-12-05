"""5 大 GTM Persona 确定性线索评分引擎 (0-100)、高管扁平提取与零幻觉破冰钩子生成。"""

from __future__ import annotations

import re

from .models import DomainEnrichment, FormDFiling, RelatedPerson, ScoringResult

VALID_PERSONAS = frozenset(
    {
        "b2b_saas_sales",
        "recruiting_staffing",
        "dev_agency_consulting",
        "vc_pe_sourcing",
        "general",
    }
)

HIGH_GROWTH_INDUSTRIES = frozenset(
    {
        "technology",
        "other technology",
        "computers",
        "telecommunications",
        "biotechnology",
        "health care",
        "other health care",
        "pharmaceuticals",
        "energy",
        "other energy",
    }
)

TECH_CORE_INDUSTRIES = frozenset(
    {
        "technology",
        "other technology",
        "computers",
        "telecommunications",
    }
)

MAJOR_STARTUP_HUBS = frozenset({"CA", "NY", "MA", "TX", "WA", "CO", "FL", "IL", "NC", "UT"})

# 职位优先级正则（越靠前越适合作为首要外联高管）
EXEC_TITLE_PRIORITY: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"\b(ceo|chief\s+executive\s+officer)\b", re.I), 100),
    (re.compile(r"\b(co-?founder|founder)\b", re.I), 95),
    (re.compile(r"\b(president)\b", re.I), 85),
    (re.compile(r"\b(cto|chief\s+technology\s+officer|cpo|chief\s+product\s+officer)\b", re.I), 80),
    (re.compile(r"\b(coo|chief\s+operating\s+officer|cfo|chief\s+financial\s+officer)\b", re.I), 75),
    (re.compile(r"\b(managing\s+director|managing\s+member|general\s+counsel)\b", re.I), 65),
)


def format_usd_compact(amount: float | None) -> str:
    """将美元数字格式化为简洁易读的 B2B 外联表达（如 $4.2M / $750K）。"""
    if amount is None or amount <= 0:
        return ""
    if amount >= 1_000_000_000:
        val = amount / 1_000_000_000
        return f"${val:.1f}B".replace(".0B", "B")
    if amount >= 1_000_000:
        val = amount / 1_000_000
        return f"${val:.1f}M".replace(".0M", "M")
    if amount >= 1_000:
        val = amount / 1_000
        return f"${val:.0f}K"
    return f"${amount:,.0f}"


def _score_person_priority(person: RelatedPerson) -> int:
    score = 0
    clarification = person.title_clarification.strip()
    for pattern, weight in EXEC_TITLE_PRIORITY:
        if pattern.search(clarification):
            score = max(score, weight)

    rels_lower = {r.lower() for r in person.relationships}
    if "executive officer" in rels_lower:
        score += 40
    if "director" in rels_lower:
        score += 20
    if "promoter" in rels_lower:
        score += 10
    return score


def select_primary_executive(filing: FormDFiling) -> tuple[str, str]:
    """从 Form D relatedPersons 与 signatureBlock 中提取最优先外联的高管姓名与职衔。"""
    if filing.related_persons:
        ranked = sorted(
            filing.related_persons,
            key=_score_person_priority,
            reverse=True,
        )
        top = ranked[0]
        title = top.title_clarification.strip()
        if not title and top.relationships:
            title = ", ".join(top.relationships)
        return top.full_name, title

    if filing.signer_name:
        return filing.signer_name, filing.signer_title or "Authorized Signer"

    return "", ""


def _resolve_lead_tier(score: int) -> str:
    if score >= 80:
        return "A - Hot Funded Lead"
    if score >= 60:
        return "B - Strong Funded Lead"
    if score >= 40:
        return "C - Emerging Lead"
    return "D - Early / Small Filing"


def build_outreach_hook(
    filing: FormDFiling,
    *,
    persona: str,
    primary_exec_name: str,
    domain_info: DomainEnrichment,
) -> str:
    """
    生成纯事实、零幻觉英文破冰钩子。
    严格约束：禁止长破折号 (— / –)、禁止 emoji、所有数字和事实必须 100% 源自当前 SEC Form D 记录。
    """
    company = filing.entity_name or "your company"
    sold_str = format_usd_compact(filing.total_amount_sold)
    offering_str = format_usd_compact(filing.total_offering_amount)
    filing_date = filing.filing_date or "recently"
    industry = filing.industry_group_type or "your sector"
    location = f"{filing.city}, {filing.state_or_country}".strip(", ")

    # 构造核心事实开场白
    if sold_str and offering_str and filing.total_offering_amount != filing.total_amount_sold:
        funding_fact = (
            f"Saw {company} reported {sold_str} sold out of a {offering_str} Form {filing.form_type} "
            f"offering on {filing_date}"
        )
    elif sold_str:
        funding_fact = f"Saw {company} reported {sold_str} sold in a Form {filing.form_type} filing on {filing_date}"
    elif offering_str:
        funding_fact = f"Saw {company} filed a {offering_str} Form {filing.form_type} offering on {filing_date}"
    else:
        funding_fact = f"Saw {company} submitted a new Form {filing.form_type} filing on {filing_date}"

    if location:
        funding_fact = f"{funding_fact} out of {location}."
    else:
        funding_fact = f"{funding_fact}."

    # 按 Persona 追加纯事实的业务切入问句
    if persona == "recruiting_staffing":
        tail = f"Post-raise {industry} teams typically ramp engineering and GTM hiring fast; are you planning key hires over the next two quarters?"
    elif persona == "dev_agency_consulting":
        tail = f"Fresh capital in {industry} often accelerates product roadmap and infrastructure milestones; are you bringing in outside engineering capacity?"
    elif persona == "vc_pe_sourcing":
        investor_note = (
            f" with {filing.total_number_already_invested} investors participating"
            if filing.total_number_already_invested and filing.total_number_already_invested > 0
            else ""
        )
        tail = f"Noted the round momentum{investor_note} in {industry}; would be glad to connect ahead of your next financing milestone."
    elif persona == "b2b_saas_sales":
        if domain_info.domain_verified and domain_info.email_provider:
            tail = f"As {company} scales post-funding in {industry}, teams running {domain_info.email_provider} often standardize GTM and ops tooling early. Open to a brief intro?"
        else:
            tail = f"As {company} puts this {industry} funding to work, are you evaluating new GTM or operational software this quarter?"
    else:
        tail = f"Congrats on the {industry} milestone; would love to connect with {primary_exec_name or 'your leadership team'} on what is next."

    hook = f"{funding_fact} {tail}".strip()
    # 双重防线：确保绝对不含长破折号或短破折号
    hook = hook.replace("\u2014", ", ").replace("\u2013", "-")
    return hook


def score_funding_lead(
    filing: FormDFiling,
    domain_info: DomainEnrichment,
    persona: str = "b2b_saas_sales",
) -> ScoringResult:
    """计算 0-100 确定性融资线索分、高管信息与纯事实破冰钩子。"""
    resolved_persona = persona if persona in VALID_PERSONAS else "b2b_saas_sales"
    score = 20  # 通过官方 SEC 实体公司校验的基础分
    signals: list[str] = []

    sold = filing.total_amount_sold or 0.0
    offering = filing.total_offering_amount or 0.0
    effective_capital = max(sold, offering * 0.5)

    # 1. 融资金额分（最高 +35）
    if sold >= 10_000_000:
        score += 35
        signals.append(f"Large verified raise: {format_usd_compact(sold)} sold")
    elif sold >= 3_000_000:
        score += 28
        signals.append(f"Series A / Seed+ scale: {format_usd_compact(sold)} sold")
    elif sold >= 1_000_000:
        score += 22
        signals.append(f"Seed round verified: {format_usd_compact(sold)} sold")
    elif sold >= 250_000:
        score += 14
        signals.append(f"Pre-seed capital closed: {format_usd_compact(sold)} sold")
    elif effective_capital >= 1_000_000:
        score += 10
        signals.append(f"Active offering target: {format_usd_compact(offering)}")

    # 2. 行业匹配与 Persona 加权（最高 +20）
    industry_lower = filing.industry_group_type.lower()
    if resolved_persona in {"b2b_saas_sales", "dev_agency_consulting"}:
        if industry_lower in TECH_CORE_INDUSTRIES:
            score += 18
            signals.append(f"Core tech sector ({filing.industry_group_type})")
        elif industry_lower in HIGH_GROWTH_INDUSTRIES:
            score += 12
            signals.append(f"High-growth sector ({filing.industry_group_type})")
    elif resolved_persona == "recruiting_staffing":
        if industry_lower in HIGH_GROWTH_INDUSTRIES:
            score += 16
            signals.append(f"High-hiring sector ({filing.industry_group_type})")
        if sold >= 2_000_000:
            score += 6
            signals.append("Post-raise hiring budget signal ($2M+ sold)")
    elif resolved_persona == "vc_pe_sourcing":
        if not filing.is_amendment:
            score += 8
            signals.append("Fresh initial Form D filing (early deal flow)")
        if industry_lower in HIGH_GROWTH_INDUSTRIES:
            score += 14
            signals.append(f"Venture-backable sector ({filing.industry_group_type})")
        if filing.total_remaining and filing.total_remaining >= 500_000:
            score += 6
            signals.append(f"Open allocation remaining ({format_usd_compact(filing.total_remaining)})")
    else:
        if industry_lower in HIGH_GROWTH_INDUSTRIES:
            score += 14
            signals.append(f"Growth industry ({filing.industry_group_type})")

    # 3. 高管决策人覆盖度（最高 +12）
    primary_exec_name, primary_exec_title = select_primary_executive(filing)
    if primary_exec_name:
        score += 8
        signals.append(f"Executive identified: {primary_exec_name}")
        if any(k in primary_exec_title.lower() for k in ("ceo", "chief", "founder", "president")):
            score += 4

    # 4. 投资人数量与 506(b)/506(c) 结构信号（最高 +8）
    if filing.total_number_already_invested and filing.total_number_already_invested >= 3:
        score += 5
        signals.append(f"Multi-investor syndicate ({filing.total_number_already_invested} investors)")
    if "506(b)" in filing.federal_exemptions or "506(c)" in filing.federal_exemptions:
        score += 3

    # 5. 企业域名与邮箱基础设施验证（最高 +10）
    if domain_info.domain_verified:
        score += 8
        signals.append(f"Verified corporate MX ({domain_info.inferred_domain}, {domain_info.email_provider})")
        if domain_info.has_dmarc:
            score += 2

    # 6. 活跃创业中心加分（+4）
    if filing.state_or_country.upper() in MAJOR_STARTUP_HUBS:
        score += 4

    final_score = max(0, min(100, int(score)))
    tier = _resolve_lead_tier(final_score)
    hook = build_outreach_hook(
        filing,
        persona=resolved_persona,
        primary_exec_name=primary_exec_name,
        domain_info=domain_info,
    )

    return ScoringResult(
        target_persona=resolved_persona,
        lead_score=final_score,
        lead_tier=tier,
        scoring_signals=signals,
        primary_executive_name=primary_exec_name,
        primary_executive_title=primary_exec_title,
        outreach_hook=hook,
    )
