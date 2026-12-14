
import html
import json
import re
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INPUT_FILE = ROOT / "data/processed/deduplicated_jobs.json"

AUTH_FIELDS = (
    "opt_status",
    "cpt_status",
    "stem_opt_status",
    "h1b_sponsorship",
    "visa_sponsorship",
)

TEXT_FIELDS = {
    "description",
    "descriptionPlain",
    "descriptionHtml",
    "description_text",
    "description_html",
    "content",
    "openingPlain",
}

SKIP_FIELDS = {
    "evidence",
    "authorization_evidence",
    "ai_disclaimer",
    "url",
    "uri",
    "apply_url",
    "job_url",
}

PROGRAMS = {
    "opt_status": (
        r"\b(?:(?:pre|post)[ -](?:completion[ -])?)?OPT\b"
        r"(?![ -]*(?:in|out|for|to)\b)|"
        r"\boptional practical training\b"
    ),
    "cpt_status": (
        r"\bCPT\b|\bcurricular practical training\b"
    ),
    "stem_opt_status": r"\bSTEM[ -]*OPT\b",
}

H1B = r"\bH[ -]*1B\b"

MENTIONS = {
    "OPT": PROGRAMS["opt_status"],
    "CPT": PROGRAMS["cpt_status"],
    "STEM OPT": PROGRAMS["stem_opt_status"],
    "H-1B": H1B,
    "F-1": r"\bF[ -]*1\b",
    "Sponsorship": r"\bsponsor(?:ship|ed|ing|s)?\b",
    "E-Verify": r"\bE[ -]*Verify\b",
}


def clean_text(value):
    if not isinstance(value, str):
        return ""

    for _ in range(3):
        new = html.unescape(value)

        if new == value:
            break

        value = new

    value = re.sub(
        r"<(?:script|style)\b[^>]*>.*?</(?:script|style)>",
        " ",
        value,
        flags=re.I | re.S,
    )

    value = re.sub(
        r"</?(?:p|div|li|br|ul|ol|h[1-6])\b[^>]*>",
        ". ",
        value,
        flags=re.I,
    )

    value = re.sub(
        r"\[([^]]+)\]\([^)]+\)",
        r"\1",
        value,
    )

    value = re.sub(
        r"https?://\S+|<[^>]+>",
        " ",
        value,
    )

    value = re.sub(
        r"\bnbsp\b",
        " ",
        value,
        flags=re.I,
    )

    value = re.sub(
        r"\bamp\b",
        "&",
        value,
        flags=re.I,
    )

    return " ".join(
        value.replace("`", "").split()
    )


def collect_text(record):
    result = []
    seen = set()

    def walk(value, field=""):
        if isinstance(value, dict):
            if (
                field in TEXT_FIELDS
                and isinstance(value.get("value"), str)
                and value.get("state") in (
                    None,
                    "known",
                    "derived",
                )
            ):
                walk(value["value"], field)

            for key, item in value.items():
                if key in SKIP_FIELDS:
                    continue

                if (
                    key == "value"
                    and field in TEXT_FIELDS
                ):
                    continue

                walk(item, key)

        elif isinstance(value, list):
            for item in value:
                walk(item, field)

        elif (
            isinstance(value, str)
            and field in TEXT_FIELDS
        ):
            text = clean_text(value)

            if (
                text
                and text.casefold() not in seen
            ):
                seen.add(text.casefold())
                result.append(text)

    walk(record.get("job") or {})
    walk(record.get("description"), "description")
    walk(record.get("source_records") or [])

    return result


def split_statements(text):
    text = re.sub(
        r"\bU\s*\.\s*S\s*\.",
        "US",
        text,
        flags=re.I,
    )

    text = re.sub(
        r"\be\s*\.\s*g\s*\.",
        "eg",
        text,
        flags=re.I,
    )

    text = re.sub(
        r"\bi\s*\.\s*e\s*\.",
        "ie",
        text,
        flags=re.I,
    )

    return [
        part.strip()
        for part in re.split(
            r"(?<=[.!?;])\s+(?=[A-Z0-9])",
            text,
        )
        if part.strip()
    ]


def excerpt(text, start, end):
    return text[
        max(0, start - 70):
        min(len(text), end + 100)
    ].strip()[:320]


def match_signals(
    text,
    positive,
    negative,
    positive_status,
    negative_status,
):
    found = []
    blocked = []

    for pattern in negative:
        for match in re.finditer(
            pattern,
            text,
            re.I,
        ):
            blocked.append(match.span())

            found.append((
                negative_status,
                excerpt(text, *match.span()),
            ))

    for pattern in positive:
        for match in re.finditer(
            pattern,
            text,
            re.I,
        ):
            overlaps = any(
                match.start() < end
                and match.end() > start
                for start, end in blocked
            )

            if not overlaps:
                found.append((
                    positive_status,
                    excerpt(text, *match.span()),
                ))

    return found


# OPT must refer to immigration, not ordinary usage.
def immigration_opt(text):
    for match in re.finditer(
        PROGRAMS["opt_status"],
        text,
        re.I,
    ):
        before = text[
            max(0, match.start() - 100):
            match.start()
        ]

        after = text[
            match.end():
            min(len(text), match.end() + 100)
        ]

        context = before + " " + after

        if re.search(
            r"\b(?:OPG\s*[/ ]\s*$|"
            r"operational planning groups?\b)",
            before,
            re.I,
        ):
            continue

        if re.search(
            r"\bOPT\s*[/\\]",
            text[
                max(0, match.start() - 5):
                match.end() + 5
            ],
            re.I,
        ):
            continue

        if re.search(
            r"\b(?:F[ -]?1|STEM|CPT|H[ -]?1B|"
            r"visa|immigration|authorization|"
            r"students?|interns?|applicants?|"
            r"candidates?|practical training|"
            r"sponsor|employment)\b",
            context,
            re.I,
        ):
            return True

        if re.search(
            r"\b(?:pre[ -]?OPT|post[ -]?OPT|"
            r"optional practical training)\b",
            text[
                max(0, match.start() - 10):
                match.end() + 20
            ],
            re.I,
        ):
            return True

    return False


def check_program(text, field, pattern):
    if field == "opt_status":
        text = re.sub(
            PROGRAMS["stem_opt_status"],
            " ",
            text,
            flags=re.I,
        )

        if not immigration_opt(text):
            return []

    program = f"(?:{pattern})"

    negative = [
        rf"\b(?:do not|does not|cannot|can.t|"
        rf"will not|won.t|aren.t able to|"
        rf"are not able to|not able to)\s+"
        rf"(?:currently\s+)?"
        rf"(?:accept|consider|allow|hire|employ)\b"
        rf".{{0,75}}?{program}",

        rf"{program}.{{0,75}}?"
        rf"\b(?:not accepted|not eligible|"
        rf"not considered|ineligible)\b",

        rf"\b(?:must not|may not|cannot|can.t)\s+"
        rf"(?:have|hold|use|be on|be based on|require)"
        rf"\b.{{0,85}}?{program}",
    ]

    positive = [
        rf"\b(?:accept|welcome|allow)\s+"
        rf"(?:\w+\s+){{0,5}}?{program}",

        rf"{program}.{{0,75}}?"
        rf"(?:candidates?|students?|applicants?)"
        rf".{{0,45}}?"
        rf"(?:invited|welcome|eligible|accepted)",

        rf"{program}.{{0,60}}?"
        rf"\b(?:is accepted|are accepted|are welcome)\b",
    ]

    return match_signals(
        text,
        positive,
        negative,
        "accepted",
        "not_accepted",
    )


def check_visa_sponsorship(text):
    negative = [
        r"\b(?:will not|cannot|can.t|won.t|"
        r"does not|do not|unable to)\b"
        r".{0,115}?\bsponsor\b",

        r"\b(?:will not|cannot|can.t|won.t|"
        r"does not|do not|unable to)\b"
        r".{0,110}?\b(?:offer|provide)\b"
        r".{0,90}?\b(?:sponsorship|"
        r"immigration[ -]related support)\b",

        r"\b(?:visa|immigration|work authorization)?"
        r"\s*sponsorship\s+(?:is\s+)?"
        r"(?:not available|not offered|"
        r"not provided|unavailable)\b",

        r"\bno\s+"
        r"(?:(?:visa|immigration)\s+)?"
        r"sponsorship\s+(?:is\s+)?"
        r"(?:available|offered|provided)\b",

        r"\bsponsorship\b.{0,150}?"
        r"\b(?:is|are|will be)\s+not\s+"
        r"(?:available|offered|provided)\b",

        r"\b(?:must not|cannot|does not|do not)"
        r"\s+require\b.{0,95}?\bsponsorship\b",

        r"\b(?:authorized to work|work authorized)"
        r"\b.{0,85}?\bwithout\s+"
        r"(?:(?:visa|immigration)\s+)?"
        r"sponsorship\b",

        r"\b(?:must|need to)\s+(?:be\s+)?"
        r"(?:eligible|authorized)\s+to\s+work"
        r"\b.{0,75}?\bwithout\s+sponsorship\b",

        r"\b(?:will not|cannot|can.t|won.t|"
        r"do not|does not|unable to)\b"
        r".{0,130}?\b(?:offer|provide)\b"
        r".{0,90}?\bimmigration[ -]related"
        r"\s+support\b",

        r"\b(?:will not|cannot|can.t|won.t|"
        r"do not|does not|unable to)\b"
        r".{0,110}?\bsponsor\b"
        r".{0,110}?\bemployment authorization\b",
    ]

    positive = [
        r"\b(?:we|our company|the employer|the company)"
        r"\s+(?:will\s+|can\s+|do\s+)?"
        r"(?:offer|provide)\s+"
        r"(?:visa|immigration)\s+sponsorship\b",

        r"\b(?:visa|immigration)\s+sponsorship"
        r"\s+(?:is\s+)?"
        r"(?:available|offered|provided)\b",

        r"\b(?:we|our company|the employer|the company)"
        r"\s+(?:will|can|does)\s+sponsor\b"
        r".{0,75}?"
        r"\b(?:visa|applicants?|candidates?|"
        r"employees?|immigration|H[ -]?1B)\b",
    ]

    return match_signals(
        text,
        positive,
        negative,
        "offered",
        "not_offered",
    )


def check_h1b(text):
    negative = [
        rf"{H1B}.{{0,80}}?"
        r"\b(?:not sponsored|not supported|"
        r"not offered|not available)\b",

        r"\b(?:will not|cannot|can.t|won.t|"
        r"do not|does not)\b"
        rf".{{0,80}}?\bsponsor\b"
        rf".{{0,60}}?{H1B}",

        rf"{H1B}.{{0,60}}?"
        r"\bsponsorship\b.{0,35}?"
        r"\b(?:not available|not offered)\b",
    ]

    positive = [
        rf"{H1B}.{{0,70}}?"
        r"\bsponsorship\s+(?:is\s+)?"
        r"(?:available|offered|provided)\b",

        r"\b(?:we\s+)?(?:will|can)\s+sponsor\b"
        rf".{{0,75}}?{H1B}",
    ]

    return match_signals(
        text,
        positive,
        negative,
        "offered",
        "not_offered",
    )


def check_everify(text):
    everify = r"\bE[ -]*Verify\b"

    negative = [
        r"\b(?:does not|do not|not)\s+"
        r"(?:use|participate in|enroll in)\s+"
        rf"(?:the\s+)?{everify}",

        r"\bnot\s+(?:enrolled|registered)"
        r"\s+in\s+"
        rf"(?:the\s+)?{everify}",
    ]

    positive = [
        r"\b(?:we|our company|the employer|the company)"
        r"\s+(?:uses?|participates? in|"
        r"is enrolled in|is registered with)\s+"
        rf"(?:the\s+)?{everify}",

        r"\b(?:uses?|participates? in|"
        r"enrolled in|registered with)\s+"
        rf"(?:the\s+)?{everify}",

        rf"{everify}\s+(?:employer|participant)\b",
    ]

    return match_signals(
        text,
        positive,
        negative,
        True,
        False,
    )


SUPPORT_DENIAL = re.compile(
    r"\b(?:will not|cannot|can.t|won.t|"
    r"does not|do not|unable to)\b"
    r".{0,150}?\b(?:sponsor|offer|provide)\b"
    r".{0,135}?"
    r"\b(?:immigration[ -]related support|"
    r"immigration support|employment authorization|"
    r"visa sponsorship|sponsorship)\b"

    r"|\b(?:immigration[ -]related support|"
    r"immigration support)\b"
    r".{0,70}?"
    r"\b(?:not available|not offered|"
    r"not provided|unavailable)\b",
    re.I,
)

CANDIDATE_DENIAL = re.compile(
    r"\b(?:must not|may not|cannot|can.t)\s+"
    r"(?:have|hold|use|be on|be based on|require)"
    r"\b.{0,120}"
    r"\b(?:work authorization|OPT|CPT)\b"

    r"|\b(?:will not|cannot|can.t|do not|does not|"
    r"aren.t able to|are not able to|not able to)"
    r"\b.{0,105}?"
    r"\b(?:hire|accept|employ|consider)\s+"
    r"(?:\w+\s+){0,5}?"
    r"(?:candidates?|applicants?|students?)"
    r"\s+(?:on|using|with|based on)\b"
    r".{0,80}"
    r"\b(?:OPT|CPT|STEM[ -]*OPT)\b",
    re.I,
)


REQUIREMENTS = {
    "citizenship_required": [
        r"\b(?:must|need(?:s)?|required|requires?)"
        r"\s+(?:to\s+)?be\s+(?:an?\s+)?"
        r"(?:US|united states|american)\s+citizen\b",

        r"\b(?:US|united states)\s+citizenship"
        r"\s+(?:is\s+)?(?:required|mandatory)\b",

        r"\b(?:US|united states)\s+citizens?\s+only\b",

        r"\bonly\s+(?:US|united states)\s+citizens\b",

        r"\b(?:requires?|requiring)\b.{0,55}"
        r"\b(?:US|united states)\s+citizenship\b",

        r"\b(?:applicants?|candidates?)\s+must"
        r"\s+be\s+(?:US|united states)\s+citizens\b",
    ],

    "permanent_residency_required": [
    r"\b(?:must|need(?:s)?|required|requires?)"
    r"\s+(?:to\s+)?(?:be|have|hold)\s+(?:an?\s+)?"
    r"(?:(?:US|united states)\s+)?(?:lawful\s+)?"
    r"permanent\s+residents?\b",

    r"\b(?:green\s*card|permanent\s+residen(?:cy|t))"
    r"\b.{0,50}"
    r"\b(?:required|mandatory|only)\b",

    r"\b(?:green\s*card\s+holders?|"
    r"permanent\s+residents?)\s+only\b",

    r"\b(?:must|need(?:s)?|required|requires?)"
    r"\s+(?:to\s+)?(?:have|hold)\s+"
    r"(?:an?\s+)?(?:(?:US|united states)\s+)?"
    r"green\s*card\b",

    r"\b(?:must|need(?:s)?|required|requires?)"
    r"\s+(?:to\s+)?be\s+(?:an?\s+)?"
    r"(?:(?:US|united states)\s+)?"
    r"green\s*card\s+holders?\b",

    r"\bonly\s+(?:(?:US|united states)\s+)?"
    r"(?:green\s*card\s+holders?|permanent\s+residents?)\b",
    ],

    "us_person_required": [
        r"\bmust\s+be\s+(?:an?\s+)?US\s+person\b",

        r"\bUS\s+persons?\s+only\b",

        r"\bUS\s+person\s+status"
        r"\s+(?:is\s+)?(?:required|mandatory)\b",

        r"\b(?:requires?|requiring)\b.{0,45}"
        r"\bUS\s+person\b",
    ],

    "existing_clearance_required": [
        r"\b(?:must|shall)\s+"
        r"(?:already\s+|currently\s+)?"
        r"(?:have|hold|possess)\b"
        r".{0,70}"
        r"\b(?:active|current|existing|secret|"
        r"top[ -]?secret|TS\s*/\s*SCI|security)\b"
        r".{0,30}\bclearance\b",

        r"\b(?:active|current|existing)\s+"
        r"(?:(?:secret|top[ -]?secret|"
        r"TS\s*/\s*SCI)\s+)?"
        r"(?:security\s+)?clearance\b"
        r".{0,40}"
        r"\b(?:required|mandatory|must)\b",

        r"\b(?:active|current|existing)\s+"
        r"(?:secret|top[ -]?secret|"
        r"TS\s*/\s*SCI)\s+clearance\b",

        r"\b(?:secret|top[ -]?secret|"
        r"TS\s*/\s*SCI)\s+clearance\b"
        r".{0,45}"
        r"\b(?:at\s+time\s+of\s+hire|"
        r"prior\s+to\s+start)\b",
    ],
}

NON_REQUIREMENT = re.compile(
    r"\b(?:without regard to|regardless of|"
    r"equal opportunity employer|"
    r"will not discriminate)\b",
    re.I,
)

NEGATED_REQUIREMENT = re.compile(
    r"\b(?:no|not|isn.t|is not|are not)\b"
    r".{0,24}"
    r"\b(?:required|mandatory|necessary)\b"
    r"|\b(?:not|never)\s+(?:a\s+)?"
    r"(?:requirement|required)\b",
    re.I,
)

CLEARANCE_POTENTIAL = re.compile(
    r"\b(?:ability|eligible|eligibility|"
    r"able|willing)\s+to\s+obtain\b"
    r"|\bcan\s+obtain\b"
    r"|\bcapable\s+of\s+obtaining\b",
    re.I,
)


def classify_student_eligibility(
    record,
    classifications=None,
):
    classifications = classifications or {}

    evidence = {}
    ambiguous = []

    for description in collect_text(record):
        for statement in split_statements(description):
            for reason, patterns in REQUIREMENTS.items():
                for pattern in patterns:
                    for match in re.finditer(
                        pattern,
                        statement,
                        re.I,
                    ):
                        nearby = statement[
                            max(0, match.start() - 65):
                            min(
                                len(statement),
                                match.end() + 65,
                            )
                        ]

                        negative_label = re.search(
                            r"\b(?:citizenship|clearance|"
                            r"permanent resident|green card)"
                            r"\s+(?:is\s+)?required"
                            r"\s*[:=-]\s*(?:no|false)\b",
                            nearby,
                            re.I,
                        )

                        if negative_label:
                            continue

                        if NON_REQUIREMENT.search(nearby):
                            continue

                        if NEGATED_REQUIREMENT.search(nearby):
                            continue

                        snippet = excerpt(
                            statement,
                            *match.span(),
                        )

                        if reason == "existing_clearance_required":
                            tail = statement[
                                match.start():
                                min(
                                    len(statement),
                                    match.end() + 110,
                                )
                            ]

                            lead = statement[
                                max(0, match.start() - 90):
                                match.start()
                            ]

                            alternative = re.search(
                                r"\b(?:or|alternatively)\b"
                                r".{0,70}",
                                tail,
                                re.I,
                            )

                            if (
                                alternative
                                and CLEARANCE_POTENTIAL.search(
                                    alternative.group()
                                )
                            ):
                                ambiguous.append(snippet)
                                continue

                            if re.search(
                                r"\b(?:eligibility|eligible|"
                                r"ability\s+to\s+obtain)\b"
                                r".{0,55}\bor\s*$",
                                lead,
                                re.I,
                            ):
                                ambiguous.append(snippet)
                                continue

                        if reason == "permanent_residency_required":
                            tail = statement[match.end():]

                            alternative = re.match(
                                r"\s*,?\s*or\s+"
                                r"(?:(?:have|hold|possess|use|be on)\s+)?"
                                r"(?:(?:valid|current|approved)\s+)?"
                                r"(?:STEM[ -]*OPT|OPT|CPT)\b",
                                tail,
                                re.I,
                            )

                            if alternative:
                                ambiguous.append(snippet)
                                continue

                        items = evidence.setdefault(
                            reason,
                            [],
                        )

                        if (
                            snippet not in items
                            and len(items) < 3
                        ):
                            items.append(snippet)

    reasons = sorted(evidence)

    conflict = any(
        classifications.get(field) == "review"
        for field in AUTH_FIELDS
    )

    if reasons:
        status = "exclude"
    elif conflict or ambiguous:
        status = "review"
    else:
        status = "keep"

    return {
        "eligibility_status": status,
        "eligibility_reasons": reasons,
        "eligibility_evidence": evidence,
        "eligibility_review_evidence": sorted(
            set(ambiguous)
        )[:3],
        "program_restrictions": {
            field: classifications.get(field, "unknown")
            for field in (
                "opt_status",
                "cpt_status",
                "stem_opt_status",
            )
        },
    }

def classify_job(record):
    result = {
        field: "unknown"
        for field in AUTH_FIELDS
    }

    result["employer_everify"] = None

    detected = {
        field: set()
        for field in AUTH_FIELDS
    }

    evidence = {}
    everify = set()

    support = {
        field: set()
        for field in PROGRAMS
    }

    support_evidence = {}

    mentions = {
        name: False
        for name in MENTIONS
    }

    def add(field, status, snippet):
        if field == "employer_everify":
            everify.add(status)
        else:
            detected[field].add(status)

        items = evidence.setdefault(field, [])

        if (
            snippet not in items
            and len(items) < 3
        ):
            items.append(snippet)

    for description in collect_text(record):
        for name, pattern in MENTIONS.items():
            if name == "OPT":
                mentions[name] |= immigration_opt(
                    description
                )
            else:
                mentions[name] |= bool(
                    re.search(
                        pattern,
                        description,
                        re.I,
                    )
                )

        for segment in split_statements(description):
            for field, pattern in PROGRAMS.items():
                matches = check_program(
                    segment,
                    field,
                    pattern,
                )

                for status, snippet in matches:
                    add(field, status, snippet)

            match = CANDIDATE_DENIAL.search(segment)

            if match:
                clause = segment[
                    match.start():
                    min(
                        len(segment),
                        match.end() + 70,
                    )
                ]

                for field, pattern in PROGRAMS.items():
                    if not re.search(
                        pattern,
                        clause,
                        re.I,
                    ):
                        continue

                    if (
                        field == "opt_status"
                        and not immigration_opt(clause)
                    ):
                        continue

                    add(
                        field,
                        "not_accepted",
                        excerpt(segment, *match.span()),
                    )

            general = check_visa_sponsorship(segment)

            if (
                re.search(H1B, segment, re.I)
                and not re.search(
                    r"\b(?:visa|immigration|"
                    r"work authorization)"
                    r"\s+sponsorship\b|"
                    r"\bimmigration[ -]related support\b",
                    segment,
                    re.I,
                )
            ):
                general = []

            for status, snippet in general:
                add(
                    "visa_sponsorship",
                    status,
                    snippet,
                )

            for status, snippet in check_h1b(segment):
                add(
                    "h1b_sponsorship",
                    status,
                    snippet,
                )

            for status, snippet in check_everify(segment):
                add(
                    "employer_everify",
                    status,
                    snippet,
                )

            denial = SUPPORT_DENIAL.search(segment)

            if denial:
                suffix = segment[
                    denial.start():
                    min(
                        len(segment),
                        denial.end() + 250,
                    )
                ]

                policy = excerpt(
                    segment,
                    denial.start(),
                    denial.end(),
                )

                for field, pattern in PROGRAMS.items():
                    if re.search(
                        pattern,
                        suffix,
                        re.I,
                    ):
                        support[field].add(
                            "not_offered"
                        )

                        items = support_evidence.setdefault(
                            field,
                            [],
                        )

                        if (
                            policy not in items
                            and len(items) < 3
                        ):
                            items.append(policy)

                if re.search(H1B, suffix, re.I):
                    add(
                        "h1b_sponsorship",
                        "not_offered",
                        policy,
                    )

    for field, statuses in detected.items():
        if len(statuses) == 1:
            result[field] = next(iter(statuses))

        elif len(statuses) > 1:
            result[field] = "review"

    # Pre-OPT alone does not confirm post-completion OPT.
    if result["opt_status"] == "accepted":
        snippets = evidence.get("opt_status", [])

        pre = any(
            re.search(
                r"\bpre[ -](?:completion[ -])?OPT\b",
                snippet,
                re.I,
            )
            for snippet in snippets
        )

        broad = any(
            re.search(
                r"\b(?:post[ -](?:completion[ -])?OPT|"
                r"accept\s+OPT|"
                r"OPT\s+(?:applicants?|candidates?)"
                r"\s+(?:are\s+)?welcome)\b",
                snippet,
                re.I,
            )
            for snippet in snippets
        )

        if pre and not broad:
            result["opt_status"] = "unknown"

    if len(everify) == 1:
        result["employer_everify"] = next(
            iter(everify)
        )

    result["authorization_evidence"] = evidence

    result["program_support"] = {
        field: (
            "not_offered"
            if support[field]
            else "unknown"
        )
        for field in PROGRAMS
    }

    result["program_support_evidence"] = support_evidence
    result["keyword_mentions"] = mentions

    result.update(
        classify_student_eligibility(
            record,
            result,
        )
    )

    return result


def transform_work_authorization(jobs):
    if not isinstance(jobs, list):
        raise ValueError("Expected JSON list")

    return [
        {
            "job_id": record.get("job_id"),
            **classify_job(record),
        }
        for record in jobs
    ]


def validate_rows(jobs, rows):
    if len(jobs) != len(rows):
        raise ValueError("Job count mismatch")

    allowed = {
        "unknown",
        "accepted",
        "not_accepted",
        "offered",
        "not_offered",
        "review",
    }

    for row in rows:
        if row["job_id"] in (None, ""):
            raise ValueError("Missing job ID")

        for field in AUTH_FIELDS:
            if row[field] not in allowed:
                raise ValueError(
                    f"Invalid status: {field}"
                )

            if (
                row[field] != "unknown"
                and not row["authorization_evidence"].get(field)
            ):
                raise ValueError(
                    f"Missing evidence: {field}"
                )

        if row["employer_everify"] not in (
            True,
            False,
            None,
        ):
            raise ValueError("Invalid E-Verify")

        if (
            row["eligibility_status"] == "exclude"
            and not row["eligibility_reasons"]
        ):
            raise ValueError(
                "Exclusion missing evidence"
            )

    print("Authorization validation: PASSED")


def test_known_statements():
    cases = [
        (
            "We do not accept OPT applicants.",
            "opt_status", "not_accepted"
        ),
        (
            "We accept OPT applicants.",
            "opt_status", "accepted"
        ),
        (
            "We may consider applicants on OPT.",
            "opt_status", "unknown"
        ),
        (
            "STEM OPT candidates are welcome.",
            "stem_opt_status", "accepted"
        ),
        (
            "We accept STEM OPT.",
            "opt_status", "unknown"
        ),
        (
            "We accept STEM OPT.",
            "stem_opt_status", "accepted"
        ),
        (
            "CPT & Pre-OPT candidates invited to apply.",
            "cpt_status", "accepted"
        ),
        (
            "CPT & Pre-OPT candidates invited to apply.",
            "opt_status", "unknown"
        ),
        (
            "We will sponsor H-1B applicants.",
            "h1b_sponsorship", "offered"
        ),
        (
            "We will sponsor H-1B applicants.",
            "visa_sponsorship", "unknown"
        ),
        (
            "We participate in E-Verify.",
            "employer_everify", True
        ),
        (
            "We do not participate in E-Verify.",
            "employer_everify", False
        ),
        (
            "Applicants must be authorized to work "
            "without sponsorship.",
            "visa_sponsorship", "not_offered"
        ),
        (
            "Our company does not offer visa sponsorship.",
            "visa_sponsorship", "not_offered"
        ),
        (
            "H-1B sponsorship is not available.",
            "visa_sponsorship", "unknown"
        ),
        (
            "H-1B sponsorship is not available.",
            "h1b_sponsorship", "not_offered"
        ),
        (
            "We offer visa sponsorship for this position.",
            "visa_sponsorship", "offered"
        ),
        (
            "We sponsored H-1B workers in 2021.",
            "h1b_sponsorship", "unknown"
        ),
        (
            "Must not have work authorization based "
            "on OPT or CPT.",
            "opt_status", "not_accepted"
        ),
        (
            "Must not have work authorization based "
            "on OPT or CPT.",
            "cpt_status", "not_accepted"
        ),
        (
            "We aren't able to sponsor visas or hire "
            "candidates on OPT or CPT work authorization.",
            "opt_status", "not_accepted"
        ),
        (
            "US Citizenship Required: No.",
            "eligibility_status", "keep"
        ),
        (
            "US Citizenship Required: Yes.",
            "eligibility_status", "exclude"
        ),
        (
            "Applicants must have an active Secret clearance "
            "and ability to obtain Top Secret.",
            "eligibility_status", "exclude"
        ),
        (
            "Active Secret clearance or ability to obtain one.",
            "eligibility_status", "review"
        ),
        (
            "The ability to obtain Secret clearance is required.",
            "eligibility_status", "keep"
        ),
        (
            "Support Joint Operational Planning Groups "
            "and Teams (OPG/OPT).",
            "OPT", False
        ),
        (
            "Support Joint Operational Planning Groups "
            "and Teams (OPG OPT).",
            "OPT", False
        ),
        (
            "Please opt in to our mailing list.",
            "OPT", False
        ),
        (
            "We accept post-completion OPT applicants.",
            "opt_status", "accepted"
        ),
        (
            "We will not sponsor a new applicant for "
            "employment authorization, or offer any "
            "immigration related support for this position "
            "(e.g. H1B, F-1 OPT, F-1 CPT).",
            "h1b_sponsorship", "not_offered"
        ),
    ]

    for description, field, expected in cases:
        row = classify_job({
            "job": {
                "description": description
            }
        })

        if field == "OPT":
            actual = row["keyword_mentions"][field]
        else:
            actual = row[field]

        assert actual == expected, (
            description,
            field,
            expected,
            actual,
        )

    print(
        f"Known statement tests: PASSED ({len(cases)} cases)"
    )


def audit_evidence(jobs, rows):
    print("\nREAL-DATA EVIDENCE AUDIT")
    print("=" * 60)

    categories = [
        ("opt_status", "accepted"),
        ("opt_status", "review"),
        ("opt_status", "not_accepted"),
        ("cpt_status", "accepted"),
        ("visa_sponsorship", "offered"),
        ("visa_sponsorship", "not_offered"),
        ("h1b_sponsorship", "not_offered"),
    ]

    for field, status in categories:
        matching = [
            (job, row)
            for job, row in zip(jobs, rows)
            if row[field] == status
        ]

        print(
            f"\n{field} = {status}: {len(matching)}"
        )

        if (
            field == "visa_sponsorship"
            and status == "offered"
        ):
            examples = matching
        else:
            examples = matching[:5]

        for job, row in examples:
            print(
                "Job:",
                job.get("source"),
                job.get("job_id"),
            )

            statements = row.get(
                "authorization_evidence",
                {},
            ).get(field, [])

            for statement in statements[:2]:
                print(
                    "Evidence:",
                    statement,
                )

    print("\nUNKNOWN POLICY EXAMPLES")

    for keyword, field in [
        ("OPT", "opt_status"),
        ("H-1B", "h1b_sponsorship"),
    ]:
        unknown = [
            (job, row)
            for job, row in zip(jobs, rows)
            if (
                row[field] == "unknown"
                and row["keyword_mentions"][keyword]
            )
        ]

        print(
            f"\n{keyword} mentioned, "
            f"status unknown: {len(unknown)}"
        )

        for job, row in unknown[:6]:
            for text in collect_text(job):
                match = re.search(
                    MENTIONS[keyword],
                    text,
                    re.I,
                )

                if match:
                    print(
                        "Job:",
                        job.get("source"),
                        job.get("job_id"),
                    )

                    print(
                        "Context:",
                        excerpt(text, *match.span()),
                    )
                    break

    print(
        "\nEvidence audit is descriptive; "
        "employer eligibility remains unconfirmed."
    )


def main():
    test_known_statements()

    with INPUT_FILE.open(encoding="utf-8") as file:
        jobs = json.load(file)

    rows = transform_work_authorization(jobs)

    validate_rows(jobs, rows)

    print("\nWORK AUTHORIZATION TRANSFORMATION")
    print("Total jobs:", len(rows))

    for field in AUTH_FIELDS + ("employer_everify",):
        counts = Counter(
            str(row[field])
            for row in rows
        )

        print(field, dict(counts))

    print("\nSTUDENT ELIGIBILITY")

    print(dict(Counter(
        row["eligibility_status"]
        for row in rows
    )))

    print("\nPROGRAM SUPPORT")

    for field in PROGRAMS:
        print(
            field,
            dict(Counter(
                row["program_support"][field]
                for row in rows
            )),
        )

    print("\nKEYWORD MENTIONS")

    for name in MENTIONS:
        print(
            name,
            sum(
                row["keyword_mentions"][name]
                for row in rows
            ),
        )

    print("\nELIGIBILITY RESTRICTION SIGNALS")

    reasons = Counter(
        reason
        for row in rows
        for reason in row["eligibility_reasons"]
    )

    print(dict(reasons))

    audit_evidence(jobs, rows)

    print("\nNo files or PostgreSQL tables modified.")

    return rows


if __name__ == "__main__":
    authorization_rows = main()
