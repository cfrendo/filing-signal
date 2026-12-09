"""Import non-derivative purchases and sales from the SEC EDGAR archive."""

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from hashlib import sha256
from io import BytesIO, TextIOWrapper
from urllib.error import HTTPError
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile


ARCHIVE = "https://www.sec.gov/Archives"
INDEX_HEADERS = {
    ("cik", "company name", "form type", "date filed", "filename"),
    ("cik", "company name", "form type", "date filed", "file name"),
}
MAX_INDEX_BYTES = 64 * 1024 * 1024
INDEX_PATH = re.compile(r"edgar/data/(\d{1,10})/(\d{10}-\d{2}-\d{6})\.txt")
SUBMISSION_HEADER = re.compile(rb"(?m)^ACCESSION NUMBER:[ \t]*(\d{10}-\d{2}-\d{6})[ \t\r]*$")
SUBMISSION_DATE = re.compile(rb"(?m)^FILED AS OF DATE:[ \t]*(\d{8})[ \t\r]*$")
PRIMARY_DOCUMENT = re.compile(rb"(?ms)^<DOCUMENT>\s*^<TYPE>[ \t]*4[ \t\r]*\n(.*?)^</DOCUMENT>")
TICKER = re.compile(r"[A-Z0-9][A-Z0-9./-]{0,15}")
DECIMAL = re.compile(r"\+?(?:\d+(?:\.\d*)?|\.\d+)", re.ASCII)
DIRECTIONS = {("P", "A"): "buy", ("S", "D"): "sell"}


def _read_index_archive(payload, url):
    try:
        with ZipFile(BytesIO(payload)) as archive:
            matches = [entry for entry in archive.infolist() if entry.filename == "master.idx"]
            if len(matches) != 1:
                raise ValueError(f"Expected one master.idx in SEC index archive at {url}")
            entry = matches[0]
            if entry.file_size > MAX_INDEX_BYTES:
                raise ValueError(f"Expanded SEC index exceeds {MAX_INDEX_BYTES} bytes at {url}")
            with archive.open(entry) as index:
                data = index.read(MAX_INDEX_BYTES + 1)
            if len(data) != entry.file_size or len(data) > MAX_INDEX_BYTES:
                raise ValueError(f"Unexpected expanded SEC index size at {url}")
            return data
    except BadZipFile as error:
        signature = payload[:4].hex() or "empty"
        raise ValueError(f"Invalid SEC index archive at {url} ({len(payload)} bytes, signature {signature})") from error


def _index_filings(payload, url):
    # Master indexes can contain Latin-1 company names. Only ASCII fields are used.
    with TextIOWrapper(BytesIO(payload.removeprefix(b"\xef\xbb\xbf")), encoding="latin-1") as lines:
        for line in lines:
            columns = tuple(column.strip().casefold() for column in line.split("|"))
            if columns in INDEX_HEADERS:
                break
        else:
            signature = payload[:4].hex() or "empty"
            raise ValueError(f"Invalid SEC master index at {url} ({len(payload)} bytes, signature {signature})")

        for line in lines:
            line = line.strip()
            if not line.strip("-"):
                continue
            fields = line.rsplit("|", 3)
            if len(fields) != 4 or "|" not in fields[0]:
                raise ValueError(f"Malformed entry in SEC master index at {url}")
            _, form_type, filed, path = fields
            # A Form 4/A may repeat original transactions. It is not a new filing for the feed.
            if form_type.strip() != "4":
                continue
            path = path.strip()
            match = INDEX_PATH.fullmatch(path)
            if not match:
                raise ValueError(f"Unexpected Form 4 path in SEC master index at {url}: {path}")
            yield date.fromisoformat(filed.strip()), path, match.group(1), match.group(2)


def _read_document(payload, accession, filed_date):
    primary = PRIMARY_DOCUMENT.search(payload)
    if not primary:
        raise ValueError(f"Missing primary Form 4 document in SEC filing {accession}")

    header = payload[:primary.start()]
    reported_accession = SUBMISSION_HEADER.search(header)
    reported_date = SUBMISSION_DATE.search(header)
    if (
        not reported_accession
        or reported_accession.group(1).decode("ascii") != accession
        or not reported_date
        or reported_date.group(1).decode("ascii") != filed_date.strftime("%Y%m%d")
    ):
        raise ValueError(f"SEC submission header does not match the index for {accession}")

    _, xml_open, wrapped_xml = primary.group(1).partition(b"<XML>")
    xml, xml_close, _ = wrapped_xml.partition(b"</XML>")
    if not (xml_open and xml_close) or b"<!DOCTYPE" in xml.upper():
        raise ValueError(f"Invalid ownership XML envelope in SEC filing {accession}")
    try:
        document = ElementTree.fromstring(xml.strip())
    except ElementTree.ParseError as error:
        raise ValueError(f"Malformed ownership XML in SEC filing {accession}") from error
    if document.tag != "ownershipDocument" or _text(document, "documentType") != "4":
        raise ValueError(f"Invalid ownership XML document in SEC filing {accession}")
    return document


def _text(element, path):
    return " ".join(element.findtext(path, "").split())


def _checked(element, path):
    return _text(element, path).lower() in {"true", "1"}


def _owner_role(owner):
    relationship = owner.find("reportingOwnerRelationship")
    if relationship is None:
        return "Reporting owner"
    title = _text(relationship, "officerTitle")
    if title:
        return title
    roles = [
        name for field, name in (
            ("isOfficer", "Officer"),
            ("isDirector", "Director"),
            ("isTenPercentOwner", "10% owner"),
            ("isOther", _text(relationship, "otherText") or "Other reporting owner"),
        )
        if _checked(relationship, field)
    ]
    return " · ".join(roles) or "Reporting owner"


def _positive_number(raw):
    # EDGAR reports decimal literals. Keep excessive digit strings out of the
    # fixed-precision calculation so the reported lot math stays exact.
    if len(raw) > 24 or not DECIMAL.fullmatch(raw):
        return None
    number = Decimal(raw)
    return number if number > 0 else None


def _json_number(number):
    return int(number) if number == number.to_integral_value() else float(number)


def _transactions(document, accession, cik, filed_date):
    ticker = _text(document, "issuer/issuerTradingSymbol").upper()
    company = _text(document, "issuer/issuerName")
    owners = {}
    for owner in document.findall("reportingOwner"):
        name = _text(owner, "reportingOwnerId/rptOwnerName")
        if name:
            owner_id = _text(owner, "reportingOwnerId/rptOwnerCik") or name
            owners[owner_id] = (name, _owner_role(owner))
    if not company or not owners or ticker in {"N/A", "NONE"} or not TICKER.fullmatch(ticker):
        return

    # Joint filers share a transaction table. Keep a single record for each group
    # of lots to avoid counting the same transaction for every reporting owner.
    person = " · ".join(name for name, _ in owners.values())
    role = next(iter(owners.values()))[1] if len(owners) == 1 else "Joint reporting owners"
    plan = _checked(document, "aff10b5One")

    lots = defaultdict(list)
    for transaction in document.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = _text(transaction, "transactionCoding/transactionCode")
        disposed = _text(transaction, "transactionAmounts/transactionAcquiredDisposedCode/value")
        direction = DIRECTIONS.get((code, disposed))
        if not direction or _checked(transaction, "transactionCoding/equitySwapInvolved"):
            continue
        security = _text(transaction, "securityTitle/value")
        trade_date = _text(transaction, "transactionDate/value")
        shares = _positive_number(_text(transaction, "transactionAmounts/transactionShares/value"))
        price = _positive_number(_text(transaction, "transactionAmounts/transactionPricePerShare/value"))
        try:
            traded = date.fromisoformat(trade_date)
        except ValueError:
            continue
        if not security or not shares or not price or traded > filed_date:
            continue
        lots[(traded, direction, security.casefold())].append((security, shares, price))

    source = f"{ARCHIVE}/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm"
    for (traded, direction, security_key), entries in lots.items():
        with localcontext() as context:
            context.prec = 64
            shares = sum(quantity for _, quantity, _ in entries)
            value = sum(quantity * price for _, quantity, price in entries)
            price = value / shares
            value = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        security_id = sha256(security_key.encode("utf-8")).hexdigest()[:16]
        yield {
            "id": f"sec-{accession}-{traded.isoformat()}-{direction}-{security_id}",
            "kind": "corporate",
            "accession": accession,
            "ticker": ticker,
            "company": company,
            "person": person,
            "role": role,
            "direction": direction,
            "tradeDate": traded.isoformat(),
            "filedDate": filed_date.isoformat(),
            "security": entries[0][0],
            "shares": _json_number(shares),
            "price": _json_number(price),
            "value": _json_number(value),
            "plan": plan,
            "lotCount": len(entries),
            "source": source,
        }


def fetch_sec_filings(start, end, get, processed=None):
    """Fetch eligible Form 4 transactions for inclusive EDGAR filing dates.

    The caller supplies the rate-limited SEC client and its declared User-Agent.
    The full-index archive covers the quarter through the last published index.
    A missing or unreadable index or indexed submission aborts the run.

    If supplied, processed maps accessions to ISO filing dates. Entries for
    newly read submissions are added after the full fetch succeeds, including
    submissions whose transactions were outside the feed's coverage.
    """
    if start > end:
        raise ValueError("SEC filing start date must be on or before the end date")
    filings = {}
    first_quarter = start.year * 4 + (start.month - 1) // 3
    last_quarter = end.year * 4 + (end.month - 1) // 3
    for quarter_number in range(first_quarter, last_quarter + 1):
        year, quarter = divmod(quarter_number, 4)
        url = f"{ARCHIVE}/edgar/full-index/{year}/QTR{quarter + 1}/master.zip"
        payload = _read_index_archive(get(url), url)
        for filed_date, path, cik, accession in _index_filings(payload, url):
            if not start <= filed_date <= end:
                continue
            prior = filings.setdefault(accession, (filed_date, path, cik))
            if prior[0] != filed_date:
                raise ValueError(f"Conflicting EDGAR filing dates for {accession}")

    # The index points to the complete SGML submission. Extracting the primary
    # XML from it uses one request per accession even when it has multiple filers.
    rows = []
    newly_processed = {}
    for accession, (filed_date, path, cik) in filings.items():
        filed = filed_date.isoformat()
        if processed is not None and processed.get(accession) == filed:
            continue
        try:
            payload = get(f"{ARCHIVE}/{path}")
        except HTTPError as error:
            if error.code != 404:
                raise
            payload = get(f"{ARCHIVE}/edgar/data/{cik}/{accession.replace('-', '')}/{accession}.txt")
        ownership = _read_document(payload, accession, filed_date)
        rows.extend(_transactions(ownership, accession, cik, filed_date))
        newly_processed[accession] = filed
    if processed is not None:
        processed.update(newly_processed)
    return rows
