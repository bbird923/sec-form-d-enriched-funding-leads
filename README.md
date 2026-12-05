# US SEC EDGAR Form D Operating Startup Funding Leads & DNS Enricher

Extract newly funded US operating startups straight from official SEC EDGAR Form D and Form D/A XML filings. Built for B2B sales teams, recruiting agencies, dev shops, and VC/PE deal sourcers who want fresh private-market funding signals before press releases hit Crunchbase or TechCrunch.

Zero headless browser overhead. Runs cleanly on 512 MB RAM using SEC EDGAR's free official feeds, `lxml` XML parsing, and async DNS MX/SPF/DMARC verification.

## Why This Actor Exists

Raw SEC Form D feeds are noisy: roughly 70% to 85% of daily filings are pooled investment funds, hedge funds, SPVs, feeder funds, REITs, or LP capital shells.

When `excludeFundsAndSpvs` is enabled (default `true`), this Actor applies a two-stage operating company filter:

1. **Zero-network pre-screening** on the Atom feed to skip obvious LP shells, SPVs, feeder funds, REITs, and capital partnerships before fetching XML.
2. **XML-level structural filtering** inspecting `industryGroupType`, `investmentFundType`, Investment Company Act `3(c)(1)` / `3(c)(7)` exemptions, entity structure, and financial/real-estate shell patterns.

You only pay (`filing-enriched`) for qualified operating startups that pass all of your filters and are pushed to the dataset.

## What Data You Get

Every dataset record is flat and ready for Clay, n8n, HubSpot, Salesforce, or Make:

- **Filing Identity**: `cik`, `accessionNumber`, `filingDate`, `formType` (`D` or `D/A`), `isAmendment`, `secFilingUrl`, `primaryXmlUrl`
- **Company Profile**: `entityName`, `entityType`, `yearOfIncorporation`, `industryGroupType`, `stateOrCountry`, `city`, `zipCode`, `phoneNumber`, `isOperatingCompany`
- **Funding Telemetry**: `totalOfferingAmount`, `totalAmountSold`, `totalRemaining`, `percentSold`, `isIndefiniteOffering`, `minimumInvestmentAccepted`, `totalNumberAlreadyInvested`, `hasNonAccreditedInvestors`, `federalExemptions` (`506(b)`, `506(c)`, etc.), `dateOfFirstSale`
- **Executive Contacts**: `primaryExecutiveName`, `primaryExecutiveTitle` (ranked for CEO / Founder / President / CTO / CFO, backfilled from the Form D signature block when available), plus the full `relatedPersons` array
- **Optional Corporate Domain & Email Verification**: `inferredDomain`, `websiteUrl`, `domainVerified`, `emailProvider` (Google Workspace, Microsoft 365, Proofpoint, etc.), `hasMx`, `hasSpf`, `hasDmarc`
- **Persona Lead Scoring & Outreach Hook**: 0-100 deterministic `leadScore`, `leadTier`, `scoringSignals`, and a factual, zero-hallucination `outreachHook` tailored to your GTM persona

## Supported Personas

- `b2b_saas_sales`: Prioritizes funded technology, biotech, and growth-stage operating companies with verified corporate email infrastructure.
- `recruiting_staffing`: Highlights post-raise teams ($2M+ sold) in high-hiring sectors ready to expand engineering and GTM headcount.
- `dev_agency_consulting`: Focuses on funded tech and product companies accelerating roadmap delivery.
- `vc_pe_sourcing`: Rewards fresh initial Form D filings (`isAmendment=false`) with open remaining allocation and active investor syndicates.
- `general`: Balanced scoring for market research and CRM enrichment.

## Example Input

```json
{
  "maxFilings": 10,
  "formTypes": ["D", "D/A"],
  "excludeFundsAndSpvs": true,
  "minAmountSoldUsd": 500000,
  "industryGroups": ["Technology", "Biotechnology", "Health Care"],
  "states": ["CA", "NY", "MA", "TX"],
  "targetPersona": "b2b_saas_sales",
  "enableDomainEnrichment": true
}
```

## Example Output Record

```json
{
  "cik": "0001987654",
  "accessionNumber": "0001987654-26-000001",
  "filingDate": "2026-12-04",
  "formType": "D",
  "isAmendment": false,
  "entityName": "Acme Bio, Inc.",
  "entityType": "Corporation",
  "yearOfIncorporation": "2023",
  "industryGroupType": "Biotechnology",
  "isOperatingCompany": true,
  "stateOrCountry": "MA",
  "city": "Cambridge",
  "zipCode": "02139",
  "phoneNumber": "617-555-0199",
  "totalOfferingAmount": 6000000,
  "totalAmountSold": 4200000,
  "totalRemaining": 1800000,
  "percentSold": 70.0,
  "totalNumberAlreadyInvested": 7,
  "hasNonAccreditedInvestors": false,
  "federalExemptions": ["506(b)"],
  "primaryExecutiveName": "Elena M Vance",
  "primaryExecutiveTitle": "Chief Executive Officer",
  "inferredDomain": "acmebio.com",
  "websiteUrl": "https://acmebio.com",
  "domainVerified": true,
  "emailProvider": "Google Workspace",
  "hasMx": true,
  "hasSpf": true,
  "hasDmarc": true,
  "targetPersona": "b2b_saas_sales",
  "leadScore": 92,
  "leadTier": "A - Hot Funded Lead",
  "outreachHook": "Saw Acme Bio, Inc. reported $4.2M sold out of a $6M Form D offering on 2026-12-04 out of Cambridge, MA. As Acme Bio, Inc. scales post-funding in Biotechnology, teams running Google Workspace often standardize GTM and ops tooling early. Open to a brief intro?"
}
```

## SEC EDGAR Fair-Access Compliance

This Actor follows SEC EDGAR fair-access guidelines:
- Sends a descriptive `User-Agent` header on every request (configurable via the `userAgent` input field).
- Enforces an async rate limit strictly `<= 6 req/s` with automatic exponential backoff on HTTP 429/503 responses.

## Pay-Per-Event Pricing

Charges one `filing-enriched` event per qualified operating startup written to the dataset. Filtered-out funds, SPVs, REITs, failed XML fetches, and records excluded by your amount/industry/state filters are never charged. Respects `maxTotalChargeUsd` and stops gracefully when your spending limit is reached.
