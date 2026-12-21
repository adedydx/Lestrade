from decimal import Decimal

from lestrade_ingest.form4_parser import parse_form4_xml

_MINIMAL_XML = b"""<?xml version="1.0"?>
<ownershipDocument>
  <schemaVersion>X0306</schemaVersion>
  <documentType>4</documentType>
  <periodOfReport>2024-01-02</periodOfReport>
  <issuer>
    <issuerCik>0000320193</issuerCik>
    <issuerName>Test Co</issuerName>
    <issuerTradingSymbol>TEST</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerCik>0001111111</rptOwnerCik>
      <rptOwnerName>Insider</rptOwnerName>
    </reportingOwnerId>
    <reportingOwnerRelationship>
      <isOfficer>1</isOfficer>
      <officerTitle>CEO</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common</value></securityTitle>
      <transactionDate>2024-01-01</transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>10</value></transactionShares>
        <transactionPricePerShare><value>2.5</value></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <ownershipNature><directOrIndirectOwnership>D</directOrIndirectOwnership></ownershipNature>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
"""


def test_parse_minimal_form4():
    p = parse_form4_xml(_MINIMAL_XML)
    assert p.document_type == "4"
    assert not p.is_amendment
    assert p.issuer_cik == "0000320193"
    assert p.insider_cik == "0001111111"
    assert len(p.transactions) == 1
    tx = p.transactions[0]
    assert tx.transaction_index == 0
    assert tx.transaction_category == "non_derivative"
    assert tx.transaction_code == "P"
    assert tx.shares == Decimal("10")
    assert tx.price_per_share == Decimal("2.5")
    assert tx.total_value == Decimal("25")
    assert tx.acquired_disposed_code == "A"
    assert tx.direct_indirect == "D"


def test_loader_does_not_store_parser_warnings_as_parse_error() -> None:
    from datetime import datetime, timezone

    from lestrade_ingest.form4_parser import ParsedFiling
    from lestrade_ingest.loader import upsert_filing_and_transactions

    captured: list[tuple] = []

    class _Cur:
        def execute(self, sql, params=None):
            captured.append((sql, params))

        def close(self):
            return None

    class _Conn:
        def cursor(self):
            return _Cur()

    parsed = ParsedFiling(
        document_type="4",
        is_amendment=False,
        schema_version="X0609",
        period_of_report=None,
        issuer_cik="0001874178",
        issuer_name="Rivian",
        issuer_ticker="RIVN",
        insider_cik="0001111708",
        insider_name="VOLKSWAGEN AG",
        insider_title="10% owner",
        parse_warnings=["multiple reportingOwner blocks (2); using first only"],
    )
    upsert_filing_and_transactions(
        _Conn(),
        "0001104659-26-054722",
        parsed,
        parsed_at=datetime(2026, 12, 21, tzinfo=timezone.utc),
    )
    insert_params = captured[0][1]
    assert insert_params[-1] is None


_EDGAR_VALUE_CHILD_XML = b"""<?xml version="1.0"?>
<ownershipDocument>
  <schemaVersion>X0609</schemaVersion>
  <documentType>4</documentType>
  <periodOfReport>2026-04-28</periodOfReport>
  <issuer>
    <issuerCik>0001894693</issuerCik>
    <issuerName>SaverOne 2014 Ltd.</issuerName>
    <issuerTradingSymbol>SVRE</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerCik>0002038439</rptOwnerCik>
      <rptOwnerName>VisionWave Holdings, Inc.</rptOwnerName>
    </reportingOwnerId>
    <reportingOwnerRelationship>
      <isDirector>1</isDirector>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Ordinary Shares</value></securityTitle>
      <transactionDate><value>2026-04-28</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1080000000</value></transactionShares>
        <transactionPricePerShare>
          <value>4.00</value>
          <footnoteId id="F1"/>
        </transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
  <footnotes>
    <footnote id="F1">Price is per ADS; each ADS represents 43,200 ordinary shares.</footnote>
  </footnotes>
</ownershipDocument>
"""


def test_parse_edgar_value_children_and_amount_footnotes() -> None:
    p = parse_form4_xml(_EDGAR_VALUE_CHILD_XML)
    assert p.period_of_report is not None
    assert p.period_of_report.isoformat() == "2026-04-28"
    tx = p.transactions[0]
    assert tx.transaction_date is not None
    assert tx.transaction_date.isoformat() == "2026-04-28"
    assert tx.shares == Decimal("1080000000")
    assert tx.price_per_share == Decimal("4.00")
    assert tx.footnote_ids == ["F1"]
    assert tx.total_value is None
    assert tx.direct_indirect == "D"
