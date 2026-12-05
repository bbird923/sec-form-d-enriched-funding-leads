"""官方 SEC EDGAR Form D primary_doc.xml 深度解析器与“实体创业公司过滤器”。"""

from __future__ import annotations

import re
from lxml import etree

from .models import FormDFiling, RelatedPerson

# SEC XML 豁免代码到人类可读 Reg D / Investment Company Act 标签的映射
EXEMPTION_CODE_MAP: dict[str, str] = {
    "04": "Rule 504",
    "04.1": "Rule 504(b)(1)(i)",
    "04.2": "Rule 504(b)(1)(ii)",
    "04.3": "Rule 504(b)(1)(iii)",
    "05": "Rule 505",
    "06b": "506(b)",
    "06c": "506(c)",
    "46": "Section 4(a)(5)",
    "3C": "Section 3(c)",
    "3C.1": "3(c)(1)",
    "3C.2": "3(c)(2)",
    "3C.3": "3(c)(3)",
    "3C.4": "3(c)(4)",
    "3C.5": "3(c)(5)",
    "3C.6": "3(c)(6)",
    "3C.7": "3(c)(7)",
    "3C.9": "3(c)(9)",
    "3C.10": "3(c)(10)",
    "3C.11": "3(c)(11)",
    "3C.12": "3(c)(12)",
    "3C.13": "3(c)(13)",
    "3C.14": "3(c)(14)",
}

# 100% 指向私募基金/投资载体的 SEC 行业类别
FUND_INDUSTRY_GROUPS = frozenset(
    {
        "pooled investment fund",
        "reits and finance",
    }
)

# 金融/地产高噪音行业（在这些行业下触发基金/SPV/壳特征将严格过滤）
FINANCIAL_OR_REAL_ESTATE_INDUSTRIES = frozenset(
    {
        "banking and financial services",
        "other banking and financial services",
        "investing",
        "investment banking",
        "commercial banking",
        "insurance",
        "real estate",
        "other real estate",
        "residential",
        "construction",
    }
)

# 强基金/SPV/Feeder/Offshore/REIT/LP 名称模式（任何行业命中均属于金融载体而非运营公司）
STRONG_FUND_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(spv|feeder|offshore|master\s+fund|parallel\s+fund|co-?invest(?:ment)?)\b", re.I),
    re.compile(r"\b(venture\s+fund|hedge\s+fund|equity\s+fund|credit\s+fund|opportunity\s+fund|growth\s+fund|income\s+fund|real\s+estate\s+fund|debt\s+fund|index\s+fund)\b", re.I),
    re.compile(r"\b(fund\s+[ivxlcdm0-9]+|fund,?\s+(?:l\.?p\.?|llc|ltd))\b", re.I),
    re.compile(r"\b(capital\s+partners|venture\s+partners|equity\s+partners|investment\s+partners|asset\s+management|wealth\s+management)\b", re.I),
    re.compile(r"\b(reit|statutory\s+trust|dst|syndicate|angel\s+list|angellist)\b", re.I),
    re.compile(r"\b(a\s+series\s+of|series\s+[a-z0-9\-]+\s+of)\b", re.I),
    re.compile(r"\b(investors,?\s+(?:l\.?p\.?|llc|ltd)|partners,?\s+l\.?p\.?)\b", re.I),
    re.compile(r"\b(ventures,?\s+(?:l\.?p\.?|i+|ii|iii|iv|v)\b)", re.I),
    re.compile(r"\b(holdings,?\s+l\.?p\.?)\b", re.I),
)

# 较弱的金融/投资载体名称模式（仅当实体类型是 LP/Trust 或行业属于金融/地产时触发，避免误杀科技实体公司）
CONTEXTUAL_SHELL_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(capital|ventures|partners|fund|holdings|properties|realty|acquisitions|trust|investments|advisors|advisers|management)\b", re.I),
)

# 明确的运营实体科技/医疗/制造行业（在缺乏强基金特征时优先保护）
OPERATING_STARTUP_INDUSTRIES = frozenset(
    {
        "technology",
        "other technology",
        "computers",
        "telecommunications",
        "biotechnology",
        "health care",
        "other health care",
        "pharmaceuticals",
        "hospitals and physicians",
        "health insurance",
        "energy",
        "other energy",
        "electric utilities",
        "energy conservation",
        "environmental services",
        "oil and gas",
        "manufacturing",
        "commercial",
        "retailing",
        "restaurants",
        "travel",
        "other travel",
        "airlines and airports",
        "lodging and conventions",
        "tourism and travel services",
        "agriculture",
        "business services",
    }
)


def _text(node: etree._Element | None, xpath: str) -> str:
    """安全提取单个子节点的去空白文本。"""
    if node is None:
        return ""
    found = node.find(xpath)
    if found is None or found.text is None:
        return ""
    return found.text.strip()


def _parse_bool(value: str) -> bool | None:
    lowered = value.strip().lower()
    if lowered in {"true", "1", "yes"}:
        return True
    if lowered in {"false", "0", "no"}:
        return False
    return None


def _parse_float(value: str) -> tuple[float | None, bool]:
    """解析美元金额字段，同时识别 SEC 常见的 'Indefinite' 标记。"""
    cleaned = value.strip()
    if not cleaned:
        return None, False
    if cleaned.lower() == "indefinite":
        return None, True
    try:
        return float(cleaned.replace(",", "")), False
    except ValueError:
        return None, False


def _parse_int(value: str) -> int | None:
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return int(float(cleaned.replace(",", "")))
    except ValueError:
        return None


def _normalize_exemption(code: str) -> str:
    cleaned = code.strip()
    if not cleaned:
        return ""
    return EXEMPTION_CODE_MAP.get(cleaned, cleaned)


def _clean_phone(phone: str) -> str:
    cleaned = re.sub(r"\s+", " ", phone).strip()
    return cleaned


def _format_person_name(first: str, middle: str, last: str) -> str:
    parts = [p.strip() for p in (first, middle, last) if p and p.strip()]
    return " ".join(parts)


def is_obvious_fund_or_spv_name(entity_name: str) -> bool:
    """
    零网络开销预筛：在下载 primary_doc.xml 之前，直接依据 Atom Feed 实体名
    剔除明显属于私募基金、SPV、Feeder、REIT 或 LP 投资载体的记录，大幅减少无效 SEC 请求。
    """
    name_clean = entity_name.strip()
    if not name_clean:
        return False
    for pattern in STRONG_FUND_NAME_PATTERNS:
        if pattern.search(name_clean):
            return True
    if re.search(r"(?:,|\s)l\.?p\.?$", name_clean, re.I):
        return True
    return False


def classify_operating_company(
    *,
    entity_name: str,
    entity_type: str,
    industry_group_type: str,
    investment_fund_type: str = "",
    federal_exemptions: list[str] | None = None,
) -> tuple[bool, str | None]:
    """
    判断申报主体是否为真正开展业务的“实体创业公司”，而非金融壳/基金/SPV/REIT。

    返回:
        (is_operating_company, exclusion_reason)
    """
    industry_lower = industry_group_type.strip().lower()
    entity_type_lower = entity_type.strip().lower()
    name_clean = entity_name.strip()
    exemptions = set(federal_exemptions or [])

    # 1. SEC XML 明确标注为投资基金类型
    if investment_fund_type.strip():
        return False, f"investment_fund_type:{investment_fund_type.strip()}"

    # 2. SEC 官方行业属于 Pooled Investment Fund / REITs
    if industry_lower in FUND_INDUSTRY_GROUPS:
        return False, f"fund_industry:{industry_group_type.strip()}"

    # 3. 申报了 1940 投资公司法 3(c)(1) 或 3(c)(7) 私募基金专属豁免
    if "3(c)(1)" in exemptions or "3(c)(7)" in exemptions or "3C.1" in exemptions or "3C.7" in exemptions:
        return False, "investment_company_act_3c1_3c7"

    # 4. 名称命中强基金 / SPV / Feeder / Offshore / REIT / Capital Partners / LP 壳特征
    for pattern in STRONG_FUND_NAME_PATTERNS:
        if pattern.search(name_clean):
            return False, f"fund_or_spv_name_pattern:{pattern.pattern[:32]}"

    # 5. 实体类型是 Limited Partnership (LP) 或 Business Trust：在 Form D 中绝大多数为基金或地产投资载体
    is_lp_or_trust = any(
        token in entity_type_lower
        for token in ("limited partnership", "business trust", "general partnership")
    )
    if is_lp_or_trust:
        if industry_lower not in OPERATING_STARTUP_INDUSTRIES:
            return False, f"lp_or_trust_entity:{entity_type.strip()}"
        for pattern in CONTEXTUAL_SHELL_NAME_PATTERNS:
            if pattern.search(name_clean):
                return False, f"lp_investment_vehicle:{entity_type.strip()}"

    # 6. 银行金融服务或地产行业下命中泛投资/资本壳名称（如 "Ironwood 1836 Capital, LLC"）
    if industry_lower in FINANCIAL_OR_REAL_ESTATE_INDUSTRIES:
        if industry_lower in {"investing", "real estate", "other real estate", "residential"}:
            return False, f"non_operating_finance_or_real_estate:{industry_group_type.strip()}"
        for pattern in CONTEXTUAL_SHELL_NAME_PATTERNS:
            if pattern.search(name_clean):
                return False, f"financial_shell_name:{industry_group_type.strip()}"

    # 7. 名称以 ", LP" / " L.P." 结尾的典型基金实体
    if re.search(r"(?:,|\s)l\.?p\.?$", name_clean, re.I):
        return False, "lp_suffix_entity"

    return True, None


def parse_form_d_xml(
    xml_content: str | bytes,
    *,
    accession_number: str = "",
    filing_date: str = "",
    sec_filing_url: str = "",
    primary_xml_url: str = "",
) -> FormDFiling:
    """将 SEC EDGAR 官方 Form D `primary_doc.xml` 解析为结构化 FormDFiling 对象。"""
    raw_bytes = xml_content.encode("utf-8") if isinstance(xml_content, str) else xml_content
    parser = etree.XMLParser(recover=True, remove_blank_text=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(raw_bytes, parser=parser)
    if root is None:
        raise ValueError("Empty or invalid Form D XML document")

    # 剥离可能存在的 XML 命名空间前缀，保证 XPath 稳定兼容不同 schemaVersion
    for elem in root.iter():
        if isinstance(elem.tag, str) and "}" in elem.tag:
            elem.tag = elem.tag.split("}", 1)[1]

    submission_type = _text(root, "submissionType") or "D"
    primary_issuer = root.find("primaryIssuer")
    offering_data = root.find("offeringData")

    cik_raw = _text(primary_issuer, "cik")
    cik = cik_raw.zfill(10) if cik_raw.isdigit() else cik_raw
    entity_name = _text(primary_issuer, "entityName")
    entity_type = _text(primary_issuer, "entityType")
    if entity_type.lower() == "other":
        other_desc = _text(primary_issuer, "entityTypeOtherDesc")
        if other_desc:
            entity_type = other_desc

    issuer_addr = primary_issuer.find("issuerAddress") if primary_issuer is not None else None
    city = _text(issuer_addr, "city")
    state_or_country = _text(issuer_addr, "stateOrCountry")
    zip_code = _text(issuer_addr, "zipCode")
    phone_number = _clean_phone(_text(primary_issuer, "issuerPhoneNumber"))

    # 成立年份兼容 value / overFiveYears / yetToBeFormed 三种官方结构
    year_node = primary_issuer.find("yearOfInc") if primary_issuer is not None else None
    year_of_inc: str | None = None
    if year_node is not None:
        val = _text(year_node, "value")
        if val:
            year_of_inc = val
        elif _parse_bool(_text(year_node, "overFiveYears")) is True:
            year_of_inc = "Over 5 Years"
        elif _parse_bool(_text(year_node, "yetToBeFormed")) is True:
            year_of_inc = "Yet to Be Formed"

    # 行业分类与投资基金类型
    industry_node = offering_data.find("industryGroup") if offering_data is not None else None
    industry_group_type = _text(industry_node, "industryGroupType")
    inv_fund_node = industry_node.find("investmentFundInfo") if industry_node is not None else None
    investment_fund_type = _text(inv_fund_node, "investmentFundType")
    industry_sub_group = investment_fund_type or _text(industry_node, "industrySubGroup")

    # 联邦豁免条款（如 506(b), 506(c), 3(c)(1), 3(c)(7)）
    federal_exemptions: list[str] = []
    exemptions_node = (
        offering_data.find("federalExemptionsExclusions") if offering_data is not None else None
    )
    if exemptions_node is not None:
        for item in exemptions_node.findall("item"):
            if item.text and item.text.strip():
                normalized = _normalize_exemption(item.text)
                if normalized and normalized not in federal_exemptions:
                    federal_exemptions.append(normalized)

    # 是否为修正申报 (D/A) 与首次出售日期
    type_of_filing = offering_data.find("typeOfFiling") if offering_data is not None else None
    is_amendment_parsed = _parse_bool(_text(type_of_filing, "newOrAmendment/isAmendment"))
    is_amendment = (
        is_amendment_parsed
        if is_amendment_parsed is not None
        else submission_type.upper().endswith("/A")
    )
    date_of_first_sale = _text(type_of_filing, "dateOfFirstSale/value") or None

    # 融资金额数据
    sales_amounts = (
        offering_data.find("offeringSalesAmounts") if offering_data is not None else None
    )
    total_offering_amount, is_indefinite = _parse_float(_text(sales_amounts, "totalOfferingAmount"))
    total_amount_sold, _ = _parse_float(_text(sales_amounts, "totalAmountSold"))
    total_remaining, rem_indefinite = _parse_float(_text(sales_amounts, "totalRemaining"))
    is_indefinite = is_indefinite or rem_indefinite

    min_investment, _ = _parse_float(_text(offering_data, "minimumInvestmentAccepted"))

    # 投资人统计
    investors_node = offering_data.find("investors") if offering_data is not None else None
    has_non_accredited = _parse_bool(_text(investors_node, "hasNonAccreditedInvestors"))
    total_already_invested = _parse_int(_text(investors_node, "totalNumberAlreadyInvested"))

    # 签名人信息（往往包含最精准的 CEO / CFO / President 职衔与签署日期）
    sig_node = offering_data.find("signatureBlock/signature") if offering_data is not None else None
    signer_name = _text(sig_node, "nameOfSigner") or _text(sig_node, "signatureName")
    signer_title = _text(sig_node, "signatureTitle")
    sig_date = _text(sig_node, "signatureDate")
    resolved_filing_date = filing_date or sig_date

    # 高管 / 创始人 / 董事成员解析
    related_persons: list[RelatedPerson] = []
    rp_list_node = root.find("relatedPersonsList")
    if rp_list_node is not None:
        for rp in rp_list_node.findall("relatedPersonInfo"):
            name_node = rp.find("relatedPersonName")
            full_name = _format_person_name(
                _text(name_node, "firstName"),
                _text(name_node, "middleName"),
                _text(name_node, "lastName"),
            )
            if not full_name:
                continue

            rels: list[str] = []
            rel_list = rp.find("relatedPersonRelationshipList")
            if rel_list is not None:
                for rel in rel_list.findall("relationship"):
                    if rel.text and rel.text.strip():
                        rels.append(rel.text.strip())

            clarification = _text(rp, "relationshipClarification")
            # 若此人同时是 Form D 签名人且 clarification 为空，则补齐其签名职衔
            if (
                not clarification
                and signer_name
                and signer_title
                and full_name.lower() == signer_name.lower()
            ):
                clarification = signer_title

            rp_addr = rp.find("relatedPersonAddress")
            related_persons.append(
                RelatedPerson(
                    full_name=full_name,
                    relationships=rels,
                    title_clarification=clarification,
                    city=_text(rp_addr, "city"),
                    state_or_country=_text(rp_addr, "stateOrCountry"),
                )
            )

    # 核心护城河：判断是否为真正的实体创业公司
    is_operating, exclusion_reason = classify_operating_company(
        entity_name=entity_name,
        entity_type=entity_type,
        industry_group_type=industry_group_type,
        investment_fund_type=investment_fund_type,
        federal_exemptions=federal_exemptions,
    )

    return FormDFiling(
        cik=cik,
        accession_number=accession_number,
        filing_date=resolved_filing_date,
        form_type=submission_type.upper(),
        is_amendment=is_amendment,
        entity_name=entity_name,
        entity_type=entity_type,
        year_of_incorporation=year_of_inc,
        industry_group_type=industry_group_type,
        industry_sub_group=industry_sub_group,
        investment_fund_type=investment_fund_type,
        state_or_country=state_or_country.upper(),
        city=city,
        zip_code=zip_code,
        phone_number=phone_number,
        total_offering_amount=total_offering_amount,
        total_amount_sold=total_amount_sold,
        total_remaining=total_remaining,
        is_indefinite_offering=is_indefinite,
        minimum_investment_accepted=min_investment,
        total_number_already_invested=total_already_invested,
        has_non_accredited_investors=has_non_accredited,
        federal_exemptions=federal_exemptions,
        date_of_first_sale=date_of_first_sale,
        related_persons=related_persons,
        signer_name=signer_name,
        signer_title=signer_title,
        sec_filing_url=sec_filing_url,
        primary_xml_url=primary_xml_url,
        is_operating_company=is_operating,
        exclusion_reason=exclusion_reason,
    )
