"""企业官网域名智能推导与异步 DNS MX/SPF/DMARC 邮箱基础设施验证引擎。"""

from __future__ import annotations

import asyncio
import re
from typing import Iterable

import dns.asyncresolver
import dns.exception

from .models import DomainEnrichment

# 清洗美国公司注册法律后缀
LEGAL_SUFFIX_RE = re.compile(
    r"\b(incorporated|inc|corp|corporation|llc|l\.l\.c|ltd|limited|co|company|pbc|lp|l\.p|llp|pllc|plc|gmbh|holdings|holding|group|international|usa|us)\b\.?",
    re.IGNORECASE,
)

# 常见停放域名 / 无效垃圾 MX 特征，命中则视为未真正启用企业邮箱
PARKED_MX_MARKERS = (
    "sedoparking.com",
    "parklogic.com",
    "parkingcrew.net",
    "bodis.com",
    "above.com",
    "hugedomains.com",
    "dan.com",
    "afternic.com",
    "domainmarket.com",
)


def infer_candidate_domains(entity_name: str, industry_group: str = "") -> list[str]:
    """
    根据 SEC Form D 实体公司名推导最多 3 个高概率企业域名。
    例如: "Acme Bio, Inc." -> ["acmebio.com", "acmebio.ai", "acmebio.io"]
    """
    cleaned = entity_name.strip()
    if not cleaned:
        return []

    # 去掉括号内说明、逗号及法律后缀
    cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
    cleaned = cleaned.replace("&", " and ")
    cleaned = LEGAL_SUFFIX_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", " ", cleaned)
    tokens = [t.lower() for t in cleaned.split() if t.strip()]
    if not tokens:
        return []

    slug = "".join(tokens)
    if len(slug) < 3 or len(slug) > 36:
        return []

    is_tech = any(
        k in industry_group.lower()
        for k in ("tech", "computer", "telecom", "biotech", "health")
    )

    tlds = [".com", ".ai", ".io"] if is_tech else [".com", ".io", ".co"]
    candidates = [f"{slug}{tld}" for tld in tlds]

    # 若首词较长且为独立品牌词（如 "Acme Robotics" -> 也尝试 "acme.com" 仅当有常见业务尾词时）
    generic_tails = {"technologies", "technology", "therapeutics", "biosciences", "robotics", "systems", "solutions", "labs", "software", "health", "medical", "energy"}
    if len(tokens) == 2 and tokens[1] in generic_tails and len(tokens[0]) >= 4:
        alt = f"{tokens[0]}.com"
        if alt not in candidates:
            candidates.insert(1, alt)

    return candidates[:3]


def classify_email_provider(mx_hosts: Iterable[str]) -> str:
    """根据 DNS MX 主机记录识别企业邮箱服务商。"""
    joined = " ".join(host.lower() for host in mx_hosts)
    if not joined:
        return ""
    if any(m in joined for m in PARKED_MX_MARKERS):
        return ""
    if "google.com" in joined or "googlemail.com" in joined or "aspmx.l.google" in joined:
        return "Google Workspace"
    if "outlook.com" in joined or "protection.outlook.com" in joined or "microsoft.com" in joined:
        return "Microsoft 365"
    if "pphosted.com" in joined or "proofpoint.com" in joined:
        return "Proofpoint"
    if "mimecast.com" in joined:
        return "Mimecast"
    if "zoho.com" in joined or "zoho.eu" in joined:
        return "Zoho Mail"
    if "protonmail.ch" in joined or "proton.me" in joined:
        return "Proton Mail"
    if "fastmail.com" in joined or "messagingengine.com" in joined:
        return "Fastmail"
    if "amazonses.com" in joined:
        return "Amazon SES"
    if "secureserver.net" in joined:
        return "GoDaddy Email"
    if "emailsrvr.com" in joined:
        return "Rackspace Email"
    if "cloudflare.net" in joined:
        return "Cloudflare Email Routing"
    return "Custom MX"


class DomainDnsEnricher:
    """轻量异步 DNS 富化器：零网页抓取开销，极速验证企业域名与 MX/SPF/DMARC。"""

    def __init__(self, timeout_secs: float = 1.5) -> None:
        self._timeout = timeout_secs
        self._resolver = dns.asyncresolver.Resolver()
        self._resolver.timeout = timeout_secs
        self._resolver.lifetime = timeout_secs

    async def _query_mx(self, domain: str) -> list[str]:
        try:
            answers = await self._resolver.resolve(domain, "MX")
            return [str(rdata.exchange).rstrip(".").lower() for rdata in answers]
        except (dns.exception.DNSException, asyncio.TimeoutError, OSError):
            return []

    async def _query_txt(self, host: str) -> list[str]:
        try:
            answers = await self._resolver.resolve(host, "TXT")
            records: list[str] = []
            for rdata in answers:
                txt = "".join(
                    part.decode("utf-8", errors="ignore") if isinstance(part, bytes) else str(part)
                    for part in getattr(rdata, "strings", [str(rdata)])
                )
                records.append(txt.strip())
            return records
        except (dns.exception.DNSException, asyncio.TimeoutError, OSError):
            return []

    async def enrich_company(
        self,
        entity_name: str,
        industry_group: str = "",
        explicit_domain: str = "",
    ) -> DomainEnrichment:
        """验证显式域名或推导候选域名的 DNS MX/SPF/DMARC 状态。"""
        candidates = (
            [explicit_domain.strip().lower()]
            if explicit_domain.strip()
            else infer_candidate_domains(entity_name, industry_group)
        )
        if not candidates:
            return DomainEnrichment()

        # 并发探测所有候选域名的 MX 记录，优先按候选顺序采纳首个拥有真实企业 MX 的域名
        mx_results = await asyncio.gather(*(self._query_mx(c) for c in candidates))
        selected_domain = ""
        selected_provider = ""

        for candidate, mx_hosts in zip(candidates, mx_results):
            if not mx_hosts:
                continue
            provider = classify_email_provider(mx_hosts)
            if provider:
                selected_domain = candidate
                selected_provider = provider
                break

        if not selected_domain:
            return DomainEnrichment(
                inferred_domain="",
                website_url="",
                domain_verified=False,
                email_provider="",
                has_mx=False,
                has_spf=None,
                has_dmarc=None,
            )

        txt_root, txt_dmarc = await asyncio.gather(
            self._query_txt(selected_domain),
            self._query_txt(f"_dmarc.{selected_domain}"),
        )
        has_spf = any("v=spf1" in rec.lower() for rec in txt_root)
        has_dmarc = any("v=dmarc1" in rec.lower() for rec in txt_dmarc)

        return DomainEnrichment(
            inferred_domain=selected_domain,
            website_url=f"https://{selected_domain}",
            domain_verified=True,
            email_provider=selected_provider,
            has_mx=True,
            has_spf=has_spf,
            has_dmarc=has_dmarc,
        )
