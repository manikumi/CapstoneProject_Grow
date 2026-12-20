"""Fixed replies (task 2.5): refusals, privacy and not covered.

These are templates, never generated text. Each refusal carries one educational
link from data/sources/official_sources.csv (checked by a test).
"""
from dataclasses import dataclass

SEBI_INTRO = "https://investor.sebi.gov.in/pdf/reference-material/ppt/PPT-8-Introduction_to_Mutual_Funds_Investing_Jan24.pdf"  # S03
AMFI_BOOKLET = "https://www.amfiindia.com/uploads/AMFI_Understanding_Mutual_Funds_IAP_Booklet_Final_Website_version_860a5b77aa.pdf"  # S05
AMFI_WITHDRAW = "https://www.mutualfundssahihai.com/en/when-can-i-withdraw-my-investment"  # S07

LINKS = {"advice": SEBI_INTRO, "comparison": AMFI_BOOKLET, "performance": AMFI_BOOKLET}

REFUSALS = {
    "advice": "I can only share facts from official sources, so I can't say whether to invest, buy or sell. "
              "SEBI's investor guide explains how mutual funds work and what to weigh: {url}",
    "comparison": "I can only share facts about one scheme at a time, so I can't say which is better. "
                  "AMFI's guide explains what to look at when you compare funds yourself: {url}",
    "performance": "I don't share returns, rankings or forecasts, because past figures can mislead. "
                   "AMFI's guide explains how to read scheme documents and performance: {url}",
}

PRIVACY = (
    "Please don't share personal details such as PAN, Aadhaar, phone, account numbers, OTPs or email. "
    "I removed them and did not process your message. Ask again without them."
)
UNCLEAR_SCHEME = "I found more than one scheme that could match. Which one do you mean? Please give the full name and plan."


@dataclass(frozen=True)
class Reply:
    kind: str
    text: str
    url: str | None = None


def refusal(kind: str) -> Reply:
    url = LINKS[kind]
    return Reply(kind, REFUSALS[kind].format(url=url), url)


def privacy_notice() -> Reply:
    return Reply("privacy", PRIVACY)


def not_covered(searched: list[str]) -> Reply:
    where = ", ".join(searched) if searched else "the official sources on file"
    return Reply("not_covered", f"I couldn't find this in the sources I searched ({where}), so I can't answer it.")


SENT_FOR_REVIEW = "Your question has been sent for review. The answer will appear here once a person has approved it."


def sent_for_review() -> Reply:
    return Reply("waiting", SENT_FOR_REVIEW)


def could_not_answer() -> Reply:
    """Shown in the chat when staff reject a draft."""
    return Reply("rejected", "Sorry, we couldn't answer this question here. SEBI's investor guide explains how "
                             f"mutual funds work: {SEBI_INTRO}", SEBI_INTRO)


def out_of_scope() -> Reply:
    return Reply("out_of_scope", "I can only answer questions about mutual fund schemes and Groww mutual fund "
                                 "support, using official sources, so I can't help with this one.")


def clarify_scheme(candidates: list[str] | None = None) -> Reply:
    """Ask which scheme is meant, listing the candidates found by the lookup tool (at most 5)."""
    if not candidates:
        return Reply("clarify", UNCLEAR_SCHEME)
    listed = "; ".join(candidates[:5])
    return Reply("clarify", f"{UNCLEAR_SCHEME} Possible matches: {listed}.")
