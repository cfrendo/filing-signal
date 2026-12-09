"""Read U.S. House Periodic Transaction Reports from the Clerk's public archive.

Coverage is limited to digitally readable member reports with unambiguous new
stock purchases and sales. Scans, unsupported layouts, amendments, exchanges,
and amounts without both endpoints are excluded. The Clerk index does not
specify party. Blank owner cells are left unspecified.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
import json
import logging
import re
import subprocess
from urllib.error import HTTPError
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile


CLERK_ARCHIVE = "https://disclosures-clerk.house.gov/public_disc"
LOGGER = logging.getLogger(__name__)
OWNER_CODES = {"SP": "Spouse", "DC": "Dependent child", "JT": "Joint"}
DATE = r"\d{1,2}/\d{1,2}/\d{4}"
TRANSACTIONS_HEADER = re.compile(
    r"^ *ID +(?P<owner>Owner) +(?P<asset>Asset) +(?P<transaction>Transaction) "
    r"+Date +Notification +(?P<amount>Amount) +Cap\."
)
TRANSACTIONS_FOOTER = re.compile(
    r"^ *(?:\* For the complete list of asset type|I +V +D\s*$|"
    r"I +P +O\s*$|C +S\s*$|Digitally Signed:)"
)
HEADER_CONTINUATION = re.compile(r"^ *(?:Type +Date +Gains >|\$200\?) *$")
TRANSACTION = re.compile(
    rf"(?<!\S)(?P<code>[A-Z](?: +\([A-Za-z]+\))?) +(?P<traded>{DATE}) "
    rf"+(?P<notified>{DATE})(?: +(?P<amount>\S.*))? *$"
)
STOCK = re.compile(r"(?P<company>.+?) +\((?P<ticker>[A-Z0-9][A-Z0-9.\-]{0,14})\) *\[ST\]")
MONEY = r"\$(\d{1,3}(?:,\d{3})*|\d+)"
VALUE_RANGE = re.compile(rf"{MONEY} *[-–] *{MONEY}")
RANGE_START = re.compile(rf"{MONEY}(?: *[-–](?: *{MONEY})?)?")
MONEY_ONLY = re.compile(MONEY)
METADATA = re.compile(r"^ *(F +S|Filing Status|S +O|Subholding Of|D|Description|L|Location) *: *(.*)$")
PLACEHOLDER = re.compile(r"^[ \u2610\u2611\u2612✓✔]*$")


@dataclass(frozen=True)
class Report:
    document: str
    year: int
    filed: date
    person: str
    district: str

    @property
    def url(self):
        return f"{CLERK_ARCHIVE}/ptr-pdfs/{self.year}/{self.document}.pdf"


def _us_date(value):
    return datetime.strptime(value, "%m/%d/%Y").date()


def _reports(start, end, get):
    seen = set()
    for year in range(start.year, end.year + 1):
        archive_name = f"{year}FD"
        data = get(f"{CLERK_ARCHIVE}/financial-pdfs/{archive_name}.ZIP")
        try:
            with ZipFile(BytesIO(data)) as archive:
                index = ElementTree.fromstring(archive.read(f"{archive_name}.xml"))
        except (BadZipFile, KeyError, ElementTree.ParseError) as error:
            raise ValueError(f"Unreadable House Clerk XML index for {year}: {error}") from error
        members = index.findall("Member")
        if index.tag != "FinancialDisclosure" or not any(member.findtext("FilingType") for member in members):
            raise ValueError(f"Unexpected House Clerk XML index format for {year}")

        for member in members:
            if member.findtext("FilingType", "").strip() != "P":
                continue
            document = member.findtext("DocID", "").strip()
            try:
                filed = _us_date(member.findtext("FilingDate", "").strip())
            except ValueError:
                LOGGER.warning("House PTR %s has an unreadable index filing date", document)
                continue
            if not start <= filed <= end:
                continue
            name_parts = [member.findtext(field, "").strip() for field in ("First", "Last", "Suffix")]
            district = member.findtext("StateDst", "").strip()
            report_year = member.findtext("Year", "").strip()
            if not (
                re.fullmatch(r"\d{6,12}", document)
                and re.fullmatch(r"\d{4}", report_year)
                and re.fullmatch(r"[A-Z]{2}\d{2}", district)
                and all(name_parts[:2])
            ):
                LOGGER.warning("House PTR %s has incomplete index metadata", document)
                continue
            key = (report_year, document)
            if key not in seen:
                seen.add(key)
                person = " ".join(part for part in name_parts if part)
                yield Report(document, int(report_year), filed, person, f"{district[:2]}-{district[2:]}")


def _table_rows(text):
    """Keep a row open across page breaks so its wrapped cells stay together."""
    pending = None
    for page, page_text in enumerate(text.split("\f"), start=1):
        columns = None
        for line in page_text.splitlines():
            header = TRANSACTIONS_HEADER.match(line)
            if header:
                columns = header
                continue
            if not columns or not line.strip() or HEADER_CONTINUATION.fullmatch(line):
                continue
            if TRANSACTIONS_FOOTER.match(line):
                if pending:
                    yield pending
                    pending = None
                columns = None
                continue

            match = TRANSACTION.search(line)
            if match and abs(match.start() - columns.start("transaction")) <= 16:
                if pending:
                    yield pending
                pending = (page, columns, line, match, [])
            elif pending:
                pending[4].append((columns, line))
    if pending:
        yield pending


def _stock_trade(columns, line, transaction, continuations, report):
    code = " ".join(transaction["code"].lower().split())
    if code not in {"p", "s", "s (full)", "s (partial)"}:
        return None

    prefix = line[:transaction.start()]
    # pdftotext adjusts inter-column spacing slightly between pages and rows.
    # An owner code must still appear in the Owner column, before asset text.
    owner_column = columns.start("owner")
    fields = re.match(r"^ *(?:\d{6,12} +)?(?:(?P<owner>[A-Z]{2}) +)?(?P<asset>\S.*)$", prefix)
    if not fields:
        return None
    asset = [fields["asset"].strip()]
    owner = fields["owner"]
    if owner and abs(fields.start("owner") - owner_column) > 2:
        asset.insert(0, owner)
        owner = None
    if owner and owner not in OWNER_CODES:
        return None

    amount_cell = transaction["amount"] or ""
    amount_start = RANGE_START.match(amount_cell)
    if not amount_start or not PLACEHOLDER.fullmatch(amount_cell[amount_start.end():]):
        return None
    amount = amount_start[0]
    details = {}
    active_detail = None
    for continuation_columns, continuation in continuations:
        metadata = METADATA.match(continuation)
        if metadata:
            active_detail = " ".join(metadata[1].split())
            details[active_detail] = " ".join(metadata[2].split())
            continue

        # A note may wrap under the asset column. Keep only the recognized
        # content; text in other cells cannot supply missing stock metadata.
        first = len(continuation) - len(continuation.lstrip())
        if active_detail:
            if first >= continuation_columns.start("asset") - 2:
                details[active_detail] += " " + " ".join(continuation.split())
            continue

        parts = re.split(r" {2,}", continuation.strip(), maxsplit=2)
        if first >= continuation_columns.start("amount") - 2:
            first_part = parts[0]
            if MONEY_ONLY.fullmatch(first_part) and amount.endswith(("-", "–")):
                amount += f" {first_part}"
            continue
        if first < continuation_columns.start("asset") - 2:
            return None
        if len(parts) > 1 and MONEY_ONLY.fullmatch(parts[1]) and amount.endswith(("-", "–")):
            amount += f" {parts.pop(1)}"
        if any(not PLACEHOLDER.fullmatch(part) for part in parts[1:]):
            return None
        asset.append(parts[0])

    status = details.get("F S", details.get("Filing Status", "")).strip().casefold()
    security = STOCK.fullmatch(" ".join(" ".join(asset).split()))
    values = VALUE_RANGE.fullmatch(amount)
    if status != "new" or not security or not values:
        return None
    try:
        traded = _us_date(transaction["traded"])
        notified = _us_date(transaction["notified"])
    except ValueError:
        return None
    minimum, maximum = (int(value.replace(",", "")) for value in values.groups())
    if not (traded <= notified <= report.filed and 0 < minimum < maximum):
        return None

    trade = {
        "ticker": security["ticker"],
        "company": security["company"],
        "direction": "buy" if code == "p" else "sell",
        "tradeDate": traded.isoformat(),
        "notificationDate": notified.isoformat(),
        "minValue": minimum,
        "maxValue": maximum,
    }
    if owner:
        trade["owner"] = OWNER_CODES[owner]
    note = []
    if code == "s (partial)":
        trade["saleType"] = "partial"
        note.append("Partial sale")
    elif code == "s (full)":
        trade["saleType"] = "full"
    subholding = details.get("S O", details.get("Subholding Of"))
    description = details.get("D", details.get("Description"))
    note.extend(filter(None, (subholding, description)))
    if note:
        trade["notes"] = " · ".join(note)
    return trade


def _extract_report(report, pdf):
    if b"%PDF-" not in pdf[:1024]:
        raise ValueError("Clerk response is not a PDF")
    output = subprocess.run(
        ["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"],
        input=pdf,
        capture_output=True,
        check=True,
        timeout=30,
    )
    text = output.stdout.decode("utf-8")
    filing = re.search(r"^ *Filing ID #([0-9]+) *$", text, re.MULTILINE)
    if filing and filing[1] != report.document:
        raise ValueError(f"PDF identifies itself as filing {filing[1]}")
    if not re.search(r"^ *Status: +Member\s*$", text, re.MULTILINE):
        LOGGER.warning("House PTR %s has no readable member filing header", report.document)
        return []
    rows = list(_table_rows(text))
    if not rows:
        LOGGER.warning("House PTR %s has no readable transaction table", report.document)

    result = []
    occurrences = Counter()
    for page, columns, line, transaction, continuations in rows:
        trade = _stock_trade(columns, line, transaction, continuations, report)
        if not trade:
            continue
        digest = sha256(json.dumps(trade, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        occurrences[digest] += 1
        result.append({
            "id": f"house-{report.document}-{digest}-{occurrences[digest]}",
            "kind": "congress",
            "chamber": "House",
            "person": report.person,
            "role": "U.S. Representative",
            "district": report.district,
            "filedDate": report.filed.isoformat(),
            "source": f"{report.url}#page={page}",
            **trade,
        })
    return result


def fetch_house_filings(start, end, get):
    """Return stock trades from House filings dated inclusively from start to end.

    ``get(url)`` supplies bytes from the official Clerk index and reports. An
    individual missing or corrupt PDF is logged and skipped. Index failures,
    general HTTP errors, or the absence of a readable file when the index lists
    candidates surface to the caller. Poppler's ``pdftotext`` must be on PATH.
    """
    if end < start:
        raise ValueError("House PTR filing date range ends before it starts")
    result = []
    attempted = 0
    readable = 0
    for report in _reports(start, end, get):
        attempted += 1
        try:
            pdf = get(report.url)
        except HTTPError as error:
            if error.code != 404:
                raise
            LOGGER.warning("House PTR %s was listed but its PDF returned HTTP 404", report.document)
            continue
        try:
            result.extend(_extract_report(report, pdf))
        except (ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            LOGGER.warning("House PTR %s could not be read: %s", report.document, error)
            continue
        readable += 1
    if attempted and not readable:
        raise RuntimeError(f"None of the {attempted} listed House PTR PDFs could be read")
    return sorted(result, key=lambda row: (row["filedDate"], row["tradeDate"], row["id"]), reverse=True)
