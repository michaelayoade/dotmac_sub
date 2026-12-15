"""Import NCC filing profiles and apply their rules without executing workbook code."""

from __future__ import annotations

import csv
import hashlib
import io
import posixpath
import re
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from pydantic import BaseModel, ConfigDict

from app.services.ncc_sla_contracts import NccSlaConfiguration, resolved_within_sla
from app.services.ncc_workbook import COLUMNS

MAX_WORKBOOK_BYTES = 2 * 1024 * 1024
_MAX_XML_BYTES = 32 * 1024 * 1024
_LAGOS = ZoneInfo("Africa/Lagos")
_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


class ProfileError(ValueError):
    """A workbook or mapping is unsupported or incomplete."""


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def field_key(value: str) -> str:
    base = value.removesuffix(" *").removesuffix(" (auto)")
    return re.sub(r"[^a-z0-9]+", "_", base.strip().lower()).strip("_")


class Field(FrozenModel):
    key: str
    header: str
    requirement: str
    kind: str
    guidance: str


class Issue(FrozenModel):
    code: str
    category_code: str
    category: str
    label: str
    description: str
    sla_hours: tuple[str, ...]


def resolve_issue(
    *,
    profile: Profile,
    mapping: Mapping,
    facts: ReportFacts,
    verified: VerifiedFacts | None,
) -> Issue | None:
    """Select the NCC issue from the same mapping for filing and pack views."""
    issue_input = (
        facts.ticket_type
        if mapping.issue_source is IssueSource.ticket_type
        else facts.recorded_code
    )
    target_code = mapping.issues.get(issue_input, "")
    if not target_code and mapping.issue_source is IssueSource.recorded_code:
        target_code = issue_input
    chosen = verified.issue_code if verified and verified.issue_code else target_code
    return next((issue for issue in profile.issues if issue.code == chosen), None)


class Profile(FrozenModel):
    fields: tuple[Field, ...]
    issues: tuple[Issue, ...]
    geography: dict[str, tuple[str, ...]]
    dropdowns: dict[str, tuple[str, ...]]
    dictionary_sha256: str
    template_sha256: str
    differences: tuple[str, ...]


class DateStyle(StrEnum):
    template = "%d/%m/%Y %H:%M:%S"
    dictionary = "%d-%m-%Y %H:%M:%S"
    accepted_csv = "%d/%m/%Y %H:%M"

    def format_timestamp(self, value: datetime) -> str:
        if self is DateStyle.accepted_csv:
            return f"{value:%d/%m/%Y} {value.hour}:{value.minute:02d}"
        return value.strftime(self.value)


class IssueSource(StrEnum):
    ticket_type = "ticket_type"
    recorded_code = "recorded_code"


class VerifiedFacts(FrozenModel):
    ticket_id: UUID
    language: str
    complaint_type: str
    note: str = ""
    escalation_reference: str = ""
    device_id: str = ""
    issue_code: str = ""
    intake_source: str = ""


class Mapping(FrozenModel):
    issue_source: IssueSource = IssueSource.ticket_type
    issues: dict[str, str] = {}
    channels: dict[str, str] = {}
    dates: DateStyle | None = None


class ReportFacts(FrozenModel):
    ticket_type: str
    recorded_code: str
    intake_channel: str
    resolution_note: str
    created_at: datetime | None = None
    resolved_at: datetime | None = None
    ticket_due_at: datetime | None = None


class FilingInput(FrozenModel):
    """Native ticket identity, the NCC observation columns, and mapping facts."""

    ticket_id: UUID
    values: tuple[str, ...]
    facts: ReportFacts

    def value(self, column: str) -> str:
        return self.values[COLUMNS.index(column)]


class FilingRow(FrozenModel):
    source_ticket_id: UUID
    ticket_id: str
    values: tuple[str, ...]
    errors: tuple[str, ...]
    issue_input: str
    issue_code: str
    intake_channel: str

    @property
    def validation_message(self) -> str:
        return (
            "[FAIL] " + "; ".join(self.errors)
            if self.errors
            else "[OK] All validations passed"
        )


class Filing(FrozenModel):
    headers: tuple[str, ...]
    rows: tuple[FilingRow, ...]

    @property
    def blocked(self) -> int:
        return sum(bool(row.errors) for row in self.rows)

    @property
    def unclassified_count(self) -> int:
        return sum(not row.issue_code for row in self.rows)

    def to_csv(self) -> bytes:
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\r\n")
        writer.writerow(self.headers)
        writer.writerows(row.values for row in self.rows)
        return output.getvalue().encode("utf-8")

    def fingerprint(self) -> str:
        return hashlib.sha256(self.to_csv()).hexdigest()


def _read_workbook(
    data: bytes, names: tuple[str, ...]
) -> dict[str, list[dict[str, str]]]:
    if not data or len(data) > MAX_WORKBOOK_BYTES:
        raise ProfileError("Each workbook must be an XLSX file under 2 MB.")
    try:
        with ZipFile(io.BytesIO(data)) as package:
            members = package.infolist()
            if (
                len(members) > 100
                or sum(part.file_size for part in members) > _MAX_XML_BYTES
            ):
                raise ProfileError("The workbook exceeds the supported expanded size.")
            if len({part.filename for part in members}) != len(members):
                raise ProfileError("The workbook contains duplicate parts.")
            if any(
                "vbaProject" in part.filename or "/externalLinks/" in part.filename
                for part in members
            ):
                raise ProfileError(
                    "Use an XLSX workbook without macros or external links."
                )
            workbook = ElementTree.fromstring(package.read("xl/workbook.xml"))
            relationships = ElementTree.fromstring(
                package.read("xl/_rels/workbook.xml.rels")
            )
            targets = {
                relation.attrib["Id"]: posixpath.normpath(
                    relation.attrib["Target"].lstrip("/")
                    if relation.attrib["Target"].startswith("/")
                    else "xl/" + relation.attrib["Target"]
                )
                for relation in relationships
                if relation.attrib["Type"].endswith("/worksheet")
                and relation.get("TargetMode") != "External"
            }
            shared = []
            if "xl/sharedStrings.xml" in package.namelist():
                strings = ElementTree.fromstring(package.read("xl/sharedStrings.xml"))
                shared = [
                    "".join(t.text or "" for t in item.iter(_MAIN + "t"))
                    for item in strings
                ]
            sheets = {
                sheet.attrib["name"]: targets[sheet.attrib[_REL]]
                for sheet in workbook.iter(_MAIN + "sheet")
            }
            result: dict[str, list[dict[str, str]]] = {}
            for name in names:
                target = sheets[name]
                if not target.startswith("xl/worksheets/"):
                    raise ProfileError(
                        "The workbook has an unsupported sheet reference."
                    )
                root = ElementTree.fromstring(package.read(target))
                rows: list[dict[str, str]] = []
                for row in root.iter(_MAIN + "row"):
                    cells = {}
                    for cell in row.findall(_MAIN + "c"):
                        if cell.find(_MAIN + "f") is not None:
                            continue
                        column = re.sub(r"\d", "", cell.attrib["r"])
                        value = cell.findtext(_MAIN + "v") or ""
                        if cell.get("t") == "s":
                            value = shared[int(value)]
                        if cell.get("t") == "inlineStr":
                            value = "".join(
                                t.text or "" for t in cell.iter(_MAIN + "t")
                            )
                        if value.strip():
                            cells[column] = value.strip()
                    rows.append(cells)
                    if name == "Data Entry":
                        break
                result[name] = rows
            return result
    except (
        BadZipFile,
        ElementTree.ParseError,
        DefusedXmlException,
        KeyError,
        ValueError,
        IndexError,
        RuntimeError,
        OSError,
    ) as exc:
        if isinstance(exc, ProfileError):
            raise
        raise ProfileError(
            "Use the NCC XLSX dictionary and validated template with their standard worksheets."
        ) from exc


def import_profile(*, dictionary: bytes, template: bytes) -> Profile:
    reference = _read_workbook(
        dictionary, ("Dictionary", "Dropdowns", "SLA by Subcategory", "States_LGAs")
    )
    workbook = _read_workbook(template, ("Data Entry", "Lookups"))
    definitions = {
        field_key(row["A"]): row
        for row in reference["Dictionary"]
        if row.get("A") and row.get("D") and row.get("E") and row["A"] != "Field Name"
    }
    if (
        not workbook["Data Entry"]
        or not workbook["Data Entry"][0]
        or not workbook["Lookups"]
    ):
        raise ProfileError(
            "The validated template has no filing header or lookup table."
        )
    headers = workbook["Data Entry"][0]
    fields = tuple(
        Field(
            key=key,
            header=header,
            requirement=definitions[key]["D"],
            kind=definitions[key]["E"],
            guidance=definitions[key].get("F", ""),
        )
        for column in sorted(headers, key=lambda name: (len(name), name))
        if (header := headers[column])
        if (key := field_key(header)) in definitions
    )
    supported = {
        "msisdn",
        "first_name",
        "last_name",
        "email",
        "age",
        "gender",
        "created_date_time",
        "subject",
        "category",
        "category_code",
        "sub_category_code",
        "description",
        "ticket_id",
        "complaint_type",
        "status",
        "resolved_date",
        "resolved_within_sla",
        "resolution_note",
        "user_note",
        "user_notes_datetime",
        "language",
        "ticket_source",
        "alt_phone_number",
        "created_by",
        "state",
        "lga",
        "town",
        "phone_type",
        "validation_status",
    }
    if (
        set(definitions) != supported
        or any(
            item.requirement
            not in {"REQUIRED", "OPTIONAL", "IF RESOLVED", "CONDITIONAL", "FORMULA"}
            or item.kind
            not in {"Text", "Integer", "Dropdown", "DateTime", "Auto-Calculated"}
            for item in fields
        )
        or len(fields) != len(workbook["Data Entry"][0])
        or len(fields) != len(definitions)
        or len({item.key for item in fields}) != len(fields)
        or not {
            "msisdn",
            "age",
            "gender",
            "created_date_time",
            "category",
            "sub_category_code",
            "ticket_id",
            "complaint_type",
            "status",
            "language",
            "ticket_source",
            "state",
            "lga",
            "category_code",
            "description",
            "validation_status",
        }
        <= definitions.keys()
    ):
        raise ProfileError(
            "The template headers and dictionary fields cannot be matched uniquely."
        )
    lookup_header, *lookup_rows = workbook["Lookups"]
    if lookup_header.get("BH") != "SUB_CODE":
        raise ProfileError("The template issue-code lookup has changed structure.")
    issue_rows = tuple(
        Issue(
            code=row["G"],
            category_code=row["A"],
            category=row["B"],
            label=f"{row['G']} - {row['H']}",
            description=row.get("J", ""),
            sla_hours=tuple(row.get(key, "") for key in "KLMN"),
        )
        for row in reference["SLA by Subcategory"]
        if all(row.get(key) for key in ("A", "B", "G", "H"))
    )
    issues = tuple(item for item in issue_rows if re.fullmatch(r"[A-Z]+\d+", item.code))
    template_labels = {
        row["BH"].partition(" - ")[0]: row["BH"] for row in lookup_rows if row.get("BH")
    }
    category_names = {item.category_code: item.category for item in issues}
    if (
        not issues
        or len({item.code for item in issues}) != len(issues)
        or {item.code for item in issues} != template_labels.keys()
        or any(
            not item.code.startswith(item.category_code)
            or category_names[item.category_code] != item.category
            for item in issues
        )
    ):
        raise ProfileError("The two workbooks disagree on which issue codes exist.")
    geography = {
        row["A"]: tuple(value.strip() for value in row["B"].split(",") if value.strip())
        for row in reference["States_LGAs"]
        if row.get("A", "").isupper() and row.get("B")
    }
    template_geography = {
        state: tuple(row[col] for row in lookup_rows if row.get(col))
        for col, state in lookup_header.items()
        if state in geography
    }
    if not geography or {k: set(v) for k, v in geography.items()} != {
        k: set(v) for k, v in template_geography.items()
    }:
        raise ProfileError("The state and LGA lookups disagree across the workbooks.")
    dropdown_lists: dict[str, list[str]] = {}
    group = ""
    for row in reference["Dropdowns"]:
        label = row.get("A", "")
        if " (Column " in label:
            group = field_key(label.split(" (Column ", 1)[0])
        elif label.isdigit() and row.get("B") and group:
            dropdown_lists.setdefault(group, []).append(row["B"])
    if not all(
        dropdown_lists.get(key)
        for key in (
            "gender",
            "status",
            "complaint_type",
            "language",
            "ticket_source",
            "resolved_within_sla",
        )
    ):
        raise ProfileError("A required dropdown is missing from the dictionary.")
    differences = [
        "Choose the date format confirmed for CAB. The supplied template uses slashes and the dictionary specifies hyphens."
    ]
    if any(item.label != template_labels[item.code] for item in issues):
        differences.append(
            "Some issue labels differ across workbooks. Filing uses the validated template's exact labels."
        )
    return Profile(
        fields=fields,
        issues=tuple(
            item.model_copy(update={"label": template_labels[item.code]})
            for item in issues
        ),
        geography=geography,
        dropdowns={key: tuple(values) for key, values in dropdown_lists.items()},
        dictionary_sha256=hashlib.sha256(dictionary).hexdigest(),
        template_sha256=hashlib.sha256(template).hexdigest(),
        differences=tuple(differences),
    )


def validation_errors(
    values: dict[str, str],
    *,
    profile: Profile,
    mapping: Mapping,
    created_at: datetime | None,
    resolved_at: datetime | None,
    verified_device_id: str = "",
) -> tuple[str, ...]:
    errors = []
    pending = values.get("status") == "Pending"
    resolved = values.get("status") == "Resolved"
    for field in profile.fields:
        value = values.get(field.key, "")
        required = (
            field.requirement == "REQUIRED"
            or (resolved and field.requirement == "IF RESOLVED")
            or (
                field.key == "phone_type" and values.get("category") == "Data Depletion"
            )
        )
        if required and (
            not value
            or value.casefold()
            in {"n/a", "na", "unknown", "not applicable", "none", "-"}
        ):
            errors.append(f"{field.header} requires a verified value.")
            continue
        if not value:
            continue
        if value.casefold() in {"n/a", "na", "not applicable"}:
            errors.append(f"{field.header} has no approved N/A exception.")
        if value.startswith(("=", "+", "@", "-")):
            errors.append(
                f"{field.header} begins with an unsupported spreadsheet formula character."
            )
        if pending and field.requirement == "IF RESOLVED":
            errors.append(f"{field.header} must be empty for Pending.")
        options = profile.dropdowns.get(field.key)
        if options and value not in options:
            errors.append(f"{field.header} must use a value from the dictionary.")
        if field.kind == "DateTime" and not _valid_date(value, mapping.dates):
            errors.append(f"{field.header} must use the selected date format.")
    state, lga = values.get("state", ""), values.get("lga", "")
    if state and state not in profile.geography:
        errors.append("State does not match the NCC lookup.")
    if lga and lga not in profile.geography.get(state, ()):
        errors.append("LGA does not match the selected state.")
    phone = values.get("msisdn", "")
    if (
        phone
        and not (phone == verified_device_id and valid_device_identifier(phone))
        and not _valid_msisdn(phone)
    ):
        errors.append(
            "MSISDN requires a Nigerian number in 234 format or a verified ISP device ID."
        )
    alt_phone = values.get("alt_phone_number", "")
    if alt_phone and not re.fullmatch(r"[0-9]{10,15}", alt_phone):
        errors.append("Alternate phone must contain 10–15 digits.")
    for key, maximum in (("resolution_note", 500), ("user_note", 300)):
        if len(values.get(key, "")) > maximum:
            errors.append(
                f"{key.replace('_', ' ').title()} exceeds {maximum} characters."
            )
    if created_at is not None:
        if created_at > datetime.now(UTC):
            errors.append("Complaint creation cannot be in the future.")
        if resolved_at is not None and resolved_at < created_at:
            errors.append("Resolution cannot precede complaint creation.")
    age = values.get("age", "")
    if age and not (re.fullmatch(r"[0-9]{1,3}", age) and 13 <= int(age) <= 150):
        errors.append("Age must be a whole number from 13 to 150.")
    for key in ("first_name", "last_name"):
        name = values.get(key, "")
        if name and (
            len(name) > 50 or not all(part.isalpha() for part in name.split("-"))
        ):
            errors.append(
                f"{key.replace('_', ' ').title()} needs a valid consumer name."
            )
    email = values.get("email", "")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        errors.append("Email must be a valid address or blank.")
    ticket = values.get("ticket_id", "")
    if ticket and (
        len(ticket) > 50 or not re.fullmatch(r"DOTMAC-\d{8}-[A-Za-z0-9-]+", ticket)
    ):
        errors.append("Ticket ID does not match the DOTMAC format or length.")
    if len(values.get("subject", "")) > 200:
        errors.append("Subject exceeds 200 characters.")
    return tuple(errors)


def _valid_msisdn(value: str) -> bool:
    return re.fullmatch(r"234[0-9]{8,11}", value) is not None


def valid_device_identifier(value: str) -> bool:
    return (
        re.fullmatch(r"[0-9A-Za-z]{3,15}", value) is not None
        and any(character.isalpha() for character in value)
        and value.casefold() not in {"unknown", "none", "notapplicable"}
    )


def _parse_date(value: str, style: DateStyle) -> datetime | None:
    try:
        parsed = datetime.strptime(value, style.value)
    except ValueError:
        return None
    return parsed if style.format_timestamp(parsed) == value else None


def _valid_date(value: str, style: DateStyle | None) -> bool:
    return style is not None and _parse_date(value, style) is not None


def _source_timestamp(value: str) -> datetime | None:
    for style in DateStyle:
        if (parsed := _parse_date(value, style)) is not None:
            return parsed.replace(tzinfo=UTC)
    return None


def project_filing(
    records: tuple[FilingInput, ...],
    *,
    profile: Profile,
    mapping: Mapping,
    reviews: dict[UUID, VerifiedFacts],
    sla_configuration: NccSlaConfiguration | None = None,
) -> Filing:
    sla_configuration = sla_configuration or NccSlaConfiguration({}, {})
    ticket_counts: dict[str, int] = {}
    for item in records:
        key = item.value("Ticket ID")
        ticket_counts[key] = ticket_counts.get(key, 0) + 1
    output = []
    for item in records:
        values = {
            field_key(key): value
            for key, value in zip(COLUMNS, item.values, strict=True)
        }
        facts = item.facts
        ticket_id = values["ticket_id"]
        verified = reviews.get(item.ticket_id)
        issue_input = (
            facts.ticket_type
            if mapping.issue_source is IssueSource.ticket_type
            else facts.recorded_code
        )
        issue = resolve_issue(
            profile=profile, mapping=mapping, facts=facts, verified=verified
        )
        values.update(
            category=issue.category if issue else "",
            category_code=issue.category_code if issue else "",
            sub_category_code=issue.label if issue else "",
            resolved_within_sla=resolved_within_sla(
                config=sla_configuration,
                category_code=issue.category_code if issue else "",
                issue_code=issue.code if issue else "",
                status=values.get("status", ""),
                created_at=facts.created_at,
                resolved_at=facts.resolved_at,
                ticket_due_at=facts.ticket_due_at,
            ),
            description=issue.description if issue else "",
            ticket_source=verified.intake_source
            if verified and verified.intake_source
            else mapping.channels.get(facts.intake_channel, ""),
            language=verified.language if verified else "",
            complaint_type=verified.complaint_type if verified else "",
            resolution_note=(
                (verified.note if verified else "") or facts.resolution_note
            )
            if values.get("status") == "Resolved"
            else "",
            validation_status="",
            msisdn=verified.device_id
            if verified and verified.device_id
            else values.get("msisdn", ""),
        )
        source_timestamps: dict[str, datetime] = {}
        for field in profile.fields:
            value = " ".join(values.get(field.key, "").split())
            if field.kind == "DateTime" and mapping.dates is not None and value:
                if (timestamp := _source_timestamp(value)) is not None:
                    source_timestamps[field.key] = timestamp
                    value = mapping.dates.format_timestamp(timestamp.astimezone(_LAGOS))
            values[field.key] = value
        errors = validation_errors(
            values,
            profile=profile,
            mapping=mapping,
            created_at=source_timestamps.get("created_date_time"),
            resolved_at=source_timestamps.get("resolved_date"),
            verified_device_id=verified.device_id if verified else "",
        )
        if ticket_counts[ticket_id] != 1:
            errors += ("Ticket ID appears more than once in this filing.",)
        output.append(
            FilingRow(
                source_ticket_id=item.ticket_id,
                ticket_id=ticket_id,
                issue_input=issue_input,
                issue_code=issue.code if issue else "",
                intake_channel=facts.intake_channel,
                values=tuple(values[item.key] for item in profile.fields),
                errors=errors,
            )
        )
    return Filing(
        headers=tuple(item.header for item in profile.fields), rows=tuple(output)
    )
