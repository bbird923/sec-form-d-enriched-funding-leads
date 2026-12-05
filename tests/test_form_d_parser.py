"""Form D XML 深度解析与“实体创业公司过滤器”单元测试。"""

from __future__ import annotations

import pytest

from src.form_d_parser import classify_operating_company, parse_form_d_xml

SAMPLE_OPERATING_STARTUP_XML = """<?xml version="1.0"?>
<edgarSubmission>
    <schemaVersion>X0708</schemaVersion>
    <submissionType>D</submissionType>
    <primaryIssuer>
        <cik>0001987654</cik>
        <entityName>Acme Bio, Inc.</entityName>
        <issuerAddress>
            <street1>500 Innovation Way</street1>
            <city>Cambridge</city>
            <stateOrCountry>MA</stateOrCountry>
            <zipCode>02139</zipCode>
        </issuerAddress>
        <issuerPhoneNumber>617-555-0199</issuerPhoneNumber>
        <entityType>Corporation</entityType>
        <yearOfInc>
            <withinFiveYears>true</withinFiveYears>
            <value>2023</value>
        </yearOfInc>
    </primaryIssuer>
    <relatedPersonsList>
        <relatedPersonInfo>
            <relatedPersonName>
                <firstName>Elena</firstName>
                <middleName>M</middleName>
                <lastName>Vance</lastName>
            </relatedPersonName>
            <relatedPersonAddress>
                <city>Cambridge</city>
                <stateOrCountry>MA</stateOrCountry>
            </relatedPersonAddress>
            <relatedPersonRelationshipList>
                <relationship>Executive Officer</relationship>
                <relationship>Director</relationship>
            </relatedPersonRelationshipList>
            <relationshipClarification></relationshipClarification>
        </relatedPersonInfo>
        <relatedPersonInfo>
            <relatedPersonName>
                <firstName>Marcus</firstName>
                <lastName>Chen</lastName>
            </relatedPersonName>
            <relatedPersonRelationshipList>
                <relationship>Director</relationship>
            </relatedPersonRelationshipList>
        </relatedPersonInfo>
    </relatedPersonsList>
    <offeringData>
        <industryGroup>
            <industryGroupType>Biotechnology</industryGroupType>
        </industryGroup>
        <federalExemptionsExclusions>
            <item>06b</item>
        </federalExemptionsExclusions>
        <typeOfFiling>
            <newOrAmendment>
                <isAmendment>false</isAmendment>
            </newOrAmendment>
            <dateOfFirstSale>
                <value>2026-11-20</value>
            </dateOfFirstSale>
        </typeOfFiling>
        <minimumInvestmentAccepted>50000</minimumInvestmentAccepted>
        <offeringSalesAmounts>
            <totalOfferingAmount>6000000</totalOfferingAmount>
            <totalAmountSold>4200000</totalAmountSold>
            <totalRemaining>1800000</totalRemaining>
        </offeringSalesAmounts>
        <investors>
            <hasNonAccreditedInvestors>false</hasNonAccreditedInvestors>
            <totalNumberAlreadyInvested>7</totalNumberAlreadyInvested>
        </investors>
        <signatureBlock>
            <signature>
                <issuerName>Acme Bio, Inc.</issuerName>
                <nameOfSigner>Elena M Vance</nameOfSigner>
                <signatureTitle>Chief Executive Officer</signatureTitle>
                <signatureDate>2026-12-04</signatureDate>
            </signature>
        </signatureBlock>
    </offeringData>
</edgarSubmission>
"""

SAMPLE_AMENDMENT_INDEFINITE_XML = """<?xml version="1.0"?>
<edgarSubmission>
    <submissionType>D/A</submissionType>
    <primaryIssuer>
        <cik>123456</cik>
        <entityName>Nova Robotics Corp.</entityName>
        <issuerAddress>
            <city>San Francisco</city>
            <stateOrCountry>ca</stateOrCountry>
            <zipCode>94107</zipCode>
        </issuerAddress>
        <entityType>Corporation</entityType>
        <yearOfInc>
            <overFiveYears>true</overFiveYears>
        </yearOfInc>
    </primaryIssuer>
    <offeringData>
        <industryGroup>
            <industryGroupType>Technology</industryGroupType>
        </industryGroup>
        <federalExemptionsExclusions>
            <item>06c</item>
        </federalExemptionsExclusions>
        <typeOfFiling>
            <newOrAmendment>
                <isAmendment>true</isAmendment>
            </newOrAmendment>
        </typeOfFiling>
        <offeringSalesAmounts>
            <totalOfferingAmount>Indefinite</totalOfferingAmount>
            <totalAmountSold>12500000</totalAmountSold>
            <totalRemaining>Indefinite</totalRemaining>
        </offeringSalesAmounts>
        <investors>
            <hasNonAccreditedInvestors>true</hasNonAccreditedInvestors>
            <totalNumberAlreadyInvested>14</totalNumberAlreadyInvested>
        </investors>
    </offeringData>
</edgarSubmission>
"""

SAMPLE_POOLED_FUND_XML = """<?xml version="1.0"?>
<edgarSubmission>
    <submissionType>D</submissionType>
    <primaryIssuer>
        <cik>0002166815</cik>
        <entityName>Astia Venture Fund II, LP</entityName>
        <entityType>Limited Partnership</entityType>
    </primaryIssuer>
    <offeringData>
        <industryGroup>
            <industryGroupType>Pooled Investment Fund</industryGroupType>
            <investmentFundInfo>
                <investmentFundType>Venture Capital Fund</investmentFundType>
            </investmentFundInfo>
        </industryGroup>
        <federalExemptionsExclusions>
            <item>06b</item>
            <item>3C.1</item>
        </federalExemptionsExclusions>
        <offeringSalesAmounts>
            <totalOfferingAmount>50000000</totalOfferingAmount>
            <totalAmountSold>18000000</totalAmountSold>
            <totalRemaining>32000000</totalRemaining>
        </offeringSalesAmounts>
    </offeringData>
</edgarSubmission>
"""


def test_parse_complete_operating_startup_xml() -> None:
    filing = parse_form_d_xml(
        SAMPLE_OPERATING_STARTUP_XML,
        accession_number="0001987654-26-000001",
        filing_date="2026-12-04",
        sec_filing_url="https://www.sec.gov/Archives/edgar/data/1987654/000198765426000001/index.htm",
        primary_xml_url="https://www.sec.gov/Archives/edgar/data/1987654/000198765426000001/primary_doc.xml",
    )
    assert filing.cik == "0001987654"
    assert filing.accession_number == "0001987654-26-000001"
    assert filing.filing_date == "2026-12-04"
    assert filing.form_type == "D"
    assert filing.is_amendment is False
    assert filing.entity_name == "Acme Bio, Inc."
    assert filing.entity_type == "Corporation"
    assert filing.year_of_incorporation == "2023"
    assert filing.industry_group_type == "Biotechnology"
    assert filing.state_or_country == "MA"
    assert filing.city == "Cambridge"
    assert filing.zip_code == "02139"
    assert filing.phone_number == "617-555-0199"
    assert filing.total_offering_amount == 6_000_000.0
    assert filing.total_amount_sold == 4_200_000.0
    assert filing.total_remaining == 1_800_000.0
    assert filing.minimum_investment_accepted == 50_000.0
    assert filing.total_number_already_invested == 7
    assert filing.has_non_accredited_investors is False
    assert filing.federal_exemptions == ["506(b)"]
    assert filing.date_of_first_sale == "2026-11-20"
    assert filing.is_operating_company is True
    assert filing.exclusion_reason is None


def test_parse_related_persons_and_signer_title_backfill() -> None:
    filing = parse_form_d_xml(SAMPLE_OPERATING_STARTUP_XML)
    assert len(filing.related_persons) == 2
    elena = filing.related_persons[0]
    assert elena.full_name == "Elena M Vance"
    assert "Executive Officer" in elena.relationships
    assert elena.title_clarification == "Chief Executive Officer"
    assert filing.related_persons[1].full_name == "Marcus Chen"


def test_parse_amendment_indefinite_offering_and_over_five_years() -> None:
    filing = parse_form_d_xml(SAMPLE_AMENDMENT_INDEFINITE_XML)
    assert filing.cik == "0000123456"
    assert filing.form_type == "D/A"
    assert filing.is_amendment is True
    assert filing.state_or_country == "CA"
    assert filing.year_of_incorporation == "Over 5 Years"
    assert filing.is_indefinite_offering is True
    assert filing.total_offering_amount is None
    assert filing.total_amount_sold == 12_500_000.0
    assert filing.has_non_accredited_investors is True
    assert filing.federal_exemptions == ["506(c)"]
    assert filing.is_operating_company is True


def test_parse_pooled_investment_fund_marked_non_operating() -> None:
    filing = parse_form_d_xml(SAMPLE_POOLED_FUND_XML)
    assert filing.is_operating_company is False
    assert filing.exclusion_reason is not None
    assert "3(c)(1)" in filing.federal_exemptions


@pytest.mark.parametrize(
    ("entity_name", "entity_type", "industry", "exemptions"),
    [
        ("Apex AI SPV LLC", "Limited Liability Company", "Other Technology", ["506(b)"]),
        ("Blue Owl Feeder Offshore Fund Ltd.", "Corporation", "Commercial", ["506(b)"]),
        ("Sequoia Capital Partners IV, L.P.", "Limited Partnership", "Other", ["506(b)"]),
        ("Horizon REIT Income Trust", "Business Trust", "REITS and Finance", ["506(c)"]),
        ("Ironwood 1836 Capital, LLC", "Limited Liability Company", "Other Real Estate", ["506(c)"]),
        ("Summit Asset Management LLC", "Limited Liability Company", "Banking and Financial Services", ["506(b)"]),
        ("AngelList Co-Invest Syndicate, a Series of AL LLC", "Limited Liability Company", "Technology", ["506(b)"]),
        ("Stealth Private Credit Vehicle LLC", "Limited Liability Company", "Other", ["506(b)", "3(c)(7)"]),
    ],
)
def test_classify_excludes_funds_spvs_reits_and_shells(
    entity_name: str,
    entity_type: str,
    industry: str,
    exemptions: list[str],
) -> None:
    is_op, reason = classify_operating_company(
        entity_name=entity_name,
        entity_type=entity_type,
        industry_group_type=industry,
        federal_exemptions=exemptions,
    )
    assert is_op is False
    assert reason is not None


@pytest.mark.parametrize(
    ("entity_name", "entity_type", "industry"),
    [
        ("Acme Bio, Inc.", "Corporation", "Biotechnology"),
        ("Linear Systems Inc.", "Corporation", "Technology"),
        ("Pulse Health Care Technologies LLC", "Limited Liability Company", "Health Care"),
        ("Helios Grid Energy Corp.", "Corporation", "Energy"),
        ("Craft Robotics Manufacturing Inc.", "Corporation", "Manufacturing"),
        ("Veridian Commercial Cloud, Inc.", "Corporation", "Commercial"),
    ],
)
def test_classify_keeps_real_operating_startups(
    entity_name: str,
    entity_type: str,
    industry: str,
) -> None:
    is_op, reason = classify_operating_company(
        entity_name=entity_name,
        entity_type=entity_type,
        industry_group_type=industry,
        federal_exemptions=["506(b)"],
    )
    assert is_op is True
    assert reason is None
