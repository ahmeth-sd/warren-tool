"""Semantic validation for M9.2 approved portfolio review output.

The provider output is untrusted.  Beyond the separate Pydantic schema, the
backend rejects any text that contains:

* a number not traceable to the approved payload (with rounding tolerance),
* a date not present in the approved payload,
* investment advice, a suitability/eligibility score, target return or other
  prohibited guarantee/advice phrasing.

The report is never persisted when validation fails.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.ai.portfolio_review_schema import PortfolioReviewContent
from app.ai.validation import PROHIBITED_PHRASES, ValidationProblem

TURKISH_MONTHS = {
    "ocak": 1,
    "şubat": 2,
    "mart": 3,
    "nisan": 4,
    "mayıs": 5,
    "haziran": 6,
    "temmuz": 7,
    "ağustos": 8,
    "eylül": 9,
    "ekim": 10,
    "kasım": 11,
    "aralık": 12,
}

EXTRA_PROHIBITED_PHRASES = (
    "uygunluk puan",
    "uygunluk skor",
    "risk uygunluk",
    "hedef getiri",
    "getiri hedefi",
    "hedef portföy",
    "hedef dağılım",
    "alım yap",
    "satış yap",
    "alım fırsat",
    "satış fırsat",
    "almanız",
    "satmanız",
    "satın alın",
    "pozisyon açın",
    "pozisyon açılmalı",
    "pozisyon artırın",
    "pozisyon azaltın",
    "portföye ekleyin",
    "portföyden çıkarın",
    "portföyü değiştir",
    "tavsiye ediyorum",
    "tavsiye ederiz",
    "tavsiye edilir",
    "öneriyorum",
    "öneriyoruz",
    "kesinlikle al",
    "kesinlikle sat",
    "garanti",
    "garantili",
    "garanti getiri",
    "getiri garant",
    "kazanç garant",
    "kesin yükselecek",
    "kesin düşecek",
)

DATE_ISO_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
DATE_NUMERIC_RE = re.compile(r"\b\d{1,2}[./]\d{1,2}[./]\d{4}\b")
DATE_TEXT_RE = re.compile(
    r"\b(?P<day>\d{1,2})\s+(?P<month>Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|"
    r"Eylül|Ekim|Kasım|Aralık)\s+(?P<year>\d{4})\b",
    re.IGNORECASE,
)
NUMBER_RE = re.compile(r"(?P<num>\d+(?:[.,]\d+)*)")

_STRING_NUMBER_KEYS = frozenset(
    {
        "label",
        "target_label",
        "objectives",
        "constraints",
        "thesis",
        "expectation",
        "change_reason",
    }
)


class PortfolioReviewOutputValidationError(Exception):
    """Raised when a schema-valid review contradicts the approved payload."""

    def __init__(self, problems: list[ValidationProblem]) -> None:
        self.problems = tuple(problems)
        detail = "; ".join(f"{problem.code}: {problem.message}" for problem in problems)
        super().__init__(detail)


def validate_portfolio_review_content(
    content: PortfolioReviewContent,
    payload: dict[str, Any],
) -> None:
    """Validate review text against the exact approved payload; raise on failure."""
    allowed_numbers, known_dates = _reference_data(payload)
    problems: list[ValidationProblem] = []
    texts = _iter_texts(content)

    for path, text in texts:
        _check_dates(path, text, known_dates, problems)
        _check_numbers(path, text, allowed_numbers, problems)

    phrase_match = _first_unnegated_prohibited_phrase(texts)
    if phrase_match is not None:
        path, phrase = phrase_match
        problems.append(
            ValidationProblem(
                code="prohibited_advice",
                message=(
                    f"{path}: değerlendirme tavsiye, uygunluk puanı, hedef getiri veya "
                    f"doğrulanamayan bir iddia içeremez: '{phrase}'."
                ),
            )
        )

    if problems:
        raise PortfolioReviewOutputValidationError(problems)


def _iter_texts(content: PortfolioReviewContent) -> list[tuple[str, str]]:
    texts: list[tuple[str, str]] = [
        ("headline", content.headline),
        ("executive_summary", content.executive_summary),
        ("portfolio_observations", content.portfolio_observations),
        ("profile_considerations", content.profile_considerations),
        ("decision_context", content.decision_context),
    ]
    texts.extend(
        (f"information_gaps[{index}]", item) for index, item in enumerate(content.information_gaps)
    )
    if content.limitations:
        texts.append(("limitations", content.limitations))
    return texts


def _reference_data(payload: dict[str, Any]) -> tuple[tuple[float, ...], frozenset[date]]:
    numbers: list[float] = []
    dates: set[date] = set()

    def walk(value: Any, key: str | None = None) -> None:
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, (int, float)):
            numbers.append(float(value))
            return
        if isinstance(value, dict):
            for child_key, child_value in value.items():
                walk(child_value, str(child_key))
            return
        if isinstance(value, list):
            for item in value:
                walk(item, key)
            return
        if isinstance(value, str):
            for parsed in _extract_dates(value):
                dates.add(parsed)
            if key in _STRING_NUMBER_KEYS:
                cleaned = _strip_dates(value)
                for match in NUMBER_RE.finditer(cleaned):
                    parsed_number = _parse_number(match.group("num"))
                    if parsed_number is not None:
                        numbers.append(parsed_number)

    walk(payload)
    return tuple(numbers), frozenset(dates)


def _extract_dates(text: str) -> list[date]:
    found: list[date] = []
    for match in DATE_ISO_RE.finditer(text):
        parsed = _parse_iso_date(match.group(0))
        if parsed is not None:
            found.append(parsed)
    for match in DATE_NUMERIC_RE.finditer(text):
        parsed = _parse_numeric_date(match.group(0))
        if parsed is not None:
            found.append(parsed)
    for match in DATE_TEXT_RE.finditer(text):
        parsed = _parse_text_date(match.group(0))
        if parsed is not None:
            found.append(parsed)
    return found


def _check_dates(
    path: str,
    text: str,
    known_dates: frozenset[date],
    problems: list[ValidationProblem],
) -> None:
    for pattern, parser in (
        (DATE_ISO_RE, _parse_iso_date),
        (DATE_NUMERIC_RE, _parse_numeric_date),
        (DATE_TEXT_RE, _parse_text_date),
    ):
        for match in pattern.finditer(text):
            token = match.group(0)
            parsed = parser(token)
            if parsed is None or parsed not in known_dates:
                problems.append(
                    ValidationProblem(
                        code="date_reference_unmatched",
                        message=f"{path}: '{token}' tarihi onaylanan bağlamda bulunamadı.",
                    )
                )


def _check_numbers(
    path: str,
    text: str,
    allowed_numbers: tuple[float, ...],
    problems: list[ValidationProblem],
) -> None:
    cleaned = _strip_dates(text)
    for match in NUMBER_RE.finditer(cleaned):
        value = _parse_number(match.group("num"))
        if value is None:
            continue
        start, end = match.span()
        suffix = cleaned[end : end + 1]
        prefix = cleaned[max(0, start - 16) : start].casefold()
        is_percentage = suffix == "%" or "yüzde" in prefix

        if is_percentage and not 0 <= abs(value) <= 100:
            problems.append(
                ValidationProblem(
                    code="percent_out_of_range",
                    message=f"{path}: yüzde değeri 0-100 aralığında değil ({value}).",
                )
            )
            continue

        if any(
            _number_matches(value, candidate, is_percentage=is_percentage)
            for candidate in allowed_numbers
        ):
            continue

        problems.append(
            ValidationProblem(
                code="numeric_claim_unverified",
                message=(
                    f"{path}: '{match.group(0)}' sayısı onaylanan bağlamdaki değerlerle eşleşmiyor."
                ),
            )
        )


_NEGATION_MARKERS = (
    "değil",
    "içermez",
    "içermiyor",
    "vermez",
    "vermiyor",
    "sunmaz",
    "yapmaz",
    "yapılmaz",
    "yapılmamıştır",
    "bulunmaz",
    "bulunmuyor",
    "yer almaz",
    "yer almıyor",
    "söz konusu değil",
    "amaçlamaz",
    "taahhüt etmez",
    "iddia etmez",
    "kullanılmaz",
    "kullanılmamıştır",
    "hesaplanmaz",
    "hesaplanmamıştır",
    "önerilmez",
    "tavsiye edilmez",
    "yoktur",
    "yok",
)


def _first_unnegated_prohibited_phrase(
    texts: list[tuple[str, str]],
) -> tuple[str, str] | None:
    """Find a prohibited phrase that is not part of a negated disclaimer."""
    for path, text in texts:
        lowered = text.casefold()
        for phrase in (*PROHIBITED_PHRASES, *EXTRA_PROHIBITED_PHRASES):
            needle = phrase.casefold()
            start = 0
            while True:
                index = lowered.find(needle, start)
                if index < 0:
                    break
                if not _phrase_is_negated(lowered, index + len(needle)):
                    return path, phrase
                start = index + len(needle)
    return None


def _phrase_is_negated(lowered_text: str, phrase_end: int) -> bool:
    suffix = lowered_text[phrase_end:]
    for terminator in (".", "!", "?", ";", "\n"):
        cut = suffix.find(terminator)
        if cut >= 0:
            suffix = suffix[:cut]
    suffix = suffix[:160]
    return any(marker in suffix for marker in _NEGATION_MARKERS)


def _number_matches(value: float, candidate: float, *, is_percentage: bool) -> bool:
    if is_percentage:
        target_value = abs(value)
        target_candidate = abs(candidate)
        if abs(target_value - target_candidate) <= 0.051:
            return True
        return any(
            abs(target_value - round(target_candidate, digits)) <= 0.051 for digits in range(5)
        )
    tolerance = max(0.051, abs(candidate) * 1e-6)
    if abs(value - candidate) <= tolerance:
        return True
    return any(abs(value - round(candidate, digits)) <= tolerance for digits in range(5))


def _strip_dates(text: str) -> str:
    cleaned = DATE_ISO_RE.sub(" ", text)
    cleaned = DATE_NUMERIC_RE.sub(" ", cleaned)
    return DATE_TEXT_RE.sub(" ", cleaned)


def _parse_iso_date(token: str) -> date | None:
    try:
        return date.fromisoformat(token)
    except ValueError:
        return None


def _parse_numeric_date(token: str) -> date | None:
    normalized = token.replace("/", ".")
    parts = normalized.split(".")
    if len(parts) != 3:
        return None
    day, month, year = (int(part) for part in parts)
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_text_date(token: str) -> date | None:
    match = DATE_TEXT_RE.fullmatch(token)
    if match is None:
        return None
    month = TURKISH_MONTHS.get(match.group("month").lower())
    if month is None:
        return None
    try:
        return date(int(match.group("year")), month, int(match.group("day")))
    except ValueError:
        return None


def _parse_number(raw: str) -> float | None:
    normalized = raw.strip().replace(" ", "")
    if not normalized:
        return None
    has_comma = "," in normalized
    has_dot = "." in normalized
    if has_comma and has_dot:
        if normalized.rfind(",") > normalized.rfind("."):
            normalized = normalized.replace(".", "").replace(",", ".")
        else:
            normalized = normalized.replace(",", "")
    elif has_comma:
        normalized = normalized.replace(",", ".")
    elif has_dot:
        if normalized.count(".") > 1:
            normalized = normalized.replace(".", "")
        else:
            integer_part, fraction = normalized.split(".")
            if len(fraction) == 3 and len(integer_part) <= 3 and integer_part != "0":
                normalized = integer_part + fraction
    try:
        return float(normalized)
    except ValueError:
        return None


__all__ = [
    "EXTRA_PROHIBITED_PHRASES",
    "PortfolioReviewOutputValidationError",
    "validate_portfolio_review_content",
]
