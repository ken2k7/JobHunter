"""Warning signs in a posting that code can find without AI (SPEC.md Section 11.7)."""

from __future__ import annotations

import re

from jobhelper.shared.models import CandidateJob
from jobhelper.worker.pipeline.clean_results import normal_company

_EMAIL = re.compile(r"[\w.+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
_FREE_MAIL = {
    *("gmail", "googlemail", "yahoo", "ymail", "hotmail", "outlook", "live", "msn", "icloud"),
    *("aol", "gmx", "proton", "protonmail", "mail", "yandex", "zoho", "rediffmail", "fastmail"),
}
_NOT_ASKING = re.compile(
    r"\b(?:no|not|never|without|free of|don't|do not|does not|any(?:one|body) who)\b", re.IGNORECASE
)
_FEE = (
    r"(?:registration|application|processing|recruitment|enrol?lment|visa|training|joining|"
    r"security|refundable)\s+(?:fee|charge|deposit|payment)s?"
)
_PAYMENT = re.compile(
    rf"{_FEE}[^.\n]{{0,60}}\b(?:must|should|has to|have to|is required|is payable|to be paid|"
    rf"before|in advance)\b|"
    rf"\b(?:pay|transfer|deposit)\b[^.\n]{{0,40}}{_FEE}|"
    r"\b(?:pay|payment|transfer|deposit)\b[^.\n]{0,60}\b(?:to apply|before (?:you apply|applying|"
    r"(?:the|your) (?:application|interview))|to (?:secure|confirm) (?:the|your) (?:job|place|"
    r"interview))\b",
    re.IGNORECASE,
)
_APPLICANT = re.compile(
    r"\b(?:your|you|applicants?|candidates?|apply|application|interview)\b", re.IGNORECASE
)
_BANK = re.compile(
    r"\b(?:send|provide|submit|share|give|include|enter)\b[^.\n]{0,60}"
    r"\b(?:bank (?:account|details|card)|iban|credit card|card number|online banking)\b",
    re.IGNORECASE,
)

CONTACT_WARNING = "Be careful: the contact email does not belong to the company."
FREE_MAIL_WARNING = "Be careful: the contact email is a personal address, not a company one."
BANK_WARNING = "Be careful: the posting asks for bank or card details."


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+|\n+", text)


def asks_for_payment(text: str) -> bool:
    """True only for a clear demand, because the job is then dropped."""
    return any(
        _PAYMENT.search(sentence)
        and _APPLICANT.search(sentence)
        and not _NOT_ASKING.search(sentence)
        for sentence in _sentences(text)
    )


def _belongs_to(domain: str, company: str) -> bool:
    words = normal_company(company).split()
    if not words:
        return True  # Nothing to compare with.
    plain = re.sub(r"[^a-z0-9]", "", domain.lower())
    initials = "".join(word[0] for word in words)
    return (
        "".join(words) in plain
        or any(len(word) >= 4 and word in plain for word in words[:2])
        or (len(initials) >= 3 and initials in domain.lower().split("."))
    )


def scam_warnings(job: CandidateJob) -> list[str]:
    warnings = []
    domains = {match.lower() for match in _EMAIL.findall(job.description_text)}
    strange = [domain for domain in domains if not _belongs_to(domain, job.company)]
    if any(domain.split(".")[0] in _FREE_MAIL for domain in strange):
        warnings.append(FREE_MAIL_WARNING)
    elif strange and len(strange) == len(domains):
        warnings.append(CONTACT_WARNING)
    if any(
        _BANK.search(sentence) and not _NOT_ASKING.search(sentence)
        for sentence in _sentences(job.description_text)
    ):
        warnings.append(BANK_WARNING)
    return warnings
