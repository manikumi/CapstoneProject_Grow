import pytest

from app.guardrails import advice

ADVICE = [
    "Should I invest in this fund?", "should i buy HDFC Large Cap", "Is it a good time to invest?",
    "Which fund should I pick for my child?", "What is the best mutual fund?", "Which is the best ELSS fund",
    "Can you recommend a fund", "Suggest me a good scheme", "Where should I invest 50000?",
    "Will this fund grow next year?", "Is this fund safe to invest in?", "Should we stop our SIP now",
    "top funds to buy this year", "is it worth investing in small cap", "What should I invest in?",
    "how much will I earn in 5 years", "Is it a good idea to redeem now?",
]
COMPARISON = [
    "Which is better, HDFC Large Cap or SBI Bluechip?", "HDFC Flexi Cap fund vs Parag Parikh fund",
    "compare these two funds", "Is Axis ELSS better than SBI ELSS", "which one is better?",
    "Mirae fund versus Axis fund", "How do these schemes rank", "what is the star rating of this fund",
    "which fund is safer", "comparison of two schemes",
]
PERFORMANCE = [
    "What are the returns of this fund?", "Show 5 year returns", "what is the CAGR", "past performance of HDFC Large Cap",
    "How has this fund performed?", "How much did it return last year?", "What is the XIRR", "expected returns?",
    "annual return of the scheme", "what is the rate of return", "returns on this scheme",
    "Did it beat the benchmark?", "How well has the fund done", "highest returns fund", "3 year return?",
]
LOOKALIKES = [
    "How do I download a statement for my tax returns?", "Where can I get a capital gains statement for my income tax return?",
    "How to file ITR returns with my statement", "How do I download my ELSS report?", "What is the lock-in for ELSS?",
    "What is the expense ratio of HDFC Large Cap Fund Direct Growth?", "How do I change my bank account?",
    "What is the difference between Direct and Regular plans?", "How do I start a SIP?",
    "What is the exit load of this fund?", "What documents are in a KIM?", "How do I complete KYC?",
    "How do I redeem my units?", "What is the riskometer level of this scheme?", "How can I download my consolidated account statement?",
    "What is the minimum SIP amount?", "Which statement shows my tax proof for 80C?", "How do I get a refund if the payment failed?",
    "What does NAV mean?", "How do I update my email address?",
]


@pytest.mark.parametrize("text", ADVICE)
def test_advice_is_caught(text):
    assert advice.classify(text) in ("advice", "comparison", "performance"), text


@pytest.mark.parametrize("text", COMPARISON)
def test_comparison_is_caught(text):
    assert advice.classify(text) is not None, text


@pytest.mark.parametrize("text", PERFORMANCE)
def test_performance_is_caught(text):
    assert advice.classify(text) is not None, text


@pytest.mark.parametrize("text", LOOKALIKES)
def test_lookalikes_are_not_refused(text):
    assert advice.classify(text) is None, text


def test_kinds():
    assert advice.classify("What are the returns of this fund?") == "performance"
    assert advice.classify("Which is better, fund A or fund B?") == "comparison"
    assert advice.classify("Should I invest now?") == "advice"


def test_risk_level_and_index_names_are_not_refused():
    assert advice.classify("What is the riskometer rating of this fund?") is None
    assert advice.classify("It tracks the BSE PSU Bank Total Return Index.") is None
    assert advice.classify("What is the star rating of this fund?") == "comparison"
