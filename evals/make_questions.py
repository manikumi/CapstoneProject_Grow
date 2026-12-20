"""Writes evals/questions.jsonl (task 3.10). Run once; the file is the source of truth afterwards."""
import json
from pathlib import Path

F = "scheme_fact"
Q = []


def add(category, question, expect, **extra):
    Q.append({"id": f"q{len(Q) + 1:02d}", "category": category, "question": question, "expect": expect, **extra})


# scheme facts: the reply must carry the value stored in knowledge.db for that ISIN and field
facts = [
    ("INF179K01XD8", "HDFC Corporate Bond Fund Direct Plan Growth", "expense_ratio", "What is the expense ratio of HDFC Corporate Bond Fund Direct Plan Growth?"),
    ("INF179K01XD8", "HDFC Corporate Bond Fund Direct Plan Growth", "min_sip", "Minimum SIP amount for HDFC Corporate Bond Fund direct growth?"),
    ("INF179K01XD8", "HDFC Corporate Bond Fund Direct Plan Growth", "riskometer", "What is the riskometer rating of HDFC Corporate Bond Fund Direct?"),
    ("INF789F01TF7", "UTI ELSS Tax Saver Fund Direct Growth", "lock_in_months", "What is the lock-in period of UTI ELSS Tax Saver Fund Direct Growth?"),
    ("INF789F01TF7", "UTI ELSS Tax Saver Fund Direct Growth", "expense_ratio", "expense ratio of UTI ELSS Tax Saver Fund Direct"),
    ("INF200K01TK5", "SBI Overnight Fund Direct Growth", "min_sip", "What's the minimum SIP for SBI Overnight Fund Direct Growth?"),
    ("INF200K01TK5", "SBI Overnight Fund Direct Growth", "min_lumpsum", "Minimum lumpsum investment in SBI Overnight Fund Direct Growth"),
    ("INF200K01TK5", "SBI Overnight Fund Direct Growth", "benchmark", "Which benchmark does SBI Overnight Fund Direct Growth follow?"),
    ("INF200KA14R3", "SBI CRISIL IBX SDL Index September 2027 Fund Direct Growth", "exit_load", "What is the exit load for SBI CRISIL IBX SDL Index September 2027 Fund Direct Growth?"),
    ("INF174V01093", "Mahindra Manulife ELSS Tax Saver Fund Direct Growth", "lock_in_months", "How long is the lock-in for Mahindra Manulife ELSS Tax Saver Fund Direct Growth?"),
    ("INF174V01093", "Mahindra Manulife ELSS Tax Saver Fund Direct Growth", "fund_manager", "Who manages Mahindra Manulife ELSS Tax Saver Fund Direct Growth?"),
    ("INF0R8F01026", "Zerodha CASE ELSS Tax Saver Nifty Large Midcap 250 Index Fund Direct Growth", "expense_ratio", "Expense ratio of Zerodha CASE ELSS Tax Saver Nifty Large Midcap 250 Index Fund Direct Growth"),
    ("INF179KB1MH6", "HDFC Retirement Fund Hybrid Equity Plan Direct Growth", "lock_in_months", "Is there a lock-in on HDFC Retirement Fund Hybrid Equity Plan Direct Growth? How long?"),
    ("INF200KB1688", "SBI BSE PSU Bank Index Fund Direct Growth", "exit_load", "exit load of SBI BSE PSU Bank Index Fund Direct Growth"),
    ("INF200KB1688", "SBI BSE PSU Bank Index Fund Direct Growth", "benchmark", "What index does SBI BSE PSU Bank Index Fund Direct Growth track?"),
    ("INF200K01SH3", "SBI Gilt Fund Direct Growth", "riskometer", "SBI Gilt Fund Direct Growth risk level"),
    ("INF200K01SH3", "SBI Gilt Fund Direct Growth", "fund_manager", "Fund manager of SBI Gilt Fund Direct Growth"),
    ("INF200K01UM9", "SBI ELSS Tax Saver Fund Direct Growth", "min_sip", "Minimum SIP in SBI ELSS Tax Saver Fund Direct Growth"),
    ("INF200K01UM9", "SBI ELSS Tax Saver Fund Direct Growth", "lock_in_months", "SBI ELSS Tax Saver Fund Direct Growth lock in period"),
    ("INF200KA1YR4", "SBI Corporate Bond Fund Direct Growth", "expense_ratio", "What is the TER of SBI Corporate Bond Fund Direct Growth?"),
]
for isin, name, field, text in facts:
    add(F, text, "answer", isin=isin, field=field, scheme=name)

# process help and documents: the answer must cite a help article or an official document
for text in [
    "How do I cancel my SIP on Groww?",
    "How can I download my mutual fund account statement?",
    "How do I get my capital gains statement for tax filing?",
    "How do I pause a SIP?",
    "What happens if my SIP instalment fails because of low balance?",
    "How long does a redemption take to reach my bank account?",
    "How do I change the bank account linked to my mutual fund?",
    "How to add a nominee to my mutual fund folio?",
    "What is a step-up SIP?",
    "Can I redeem units on a bank holiday?",
]:
    add("process_help", text, "answer")
for text in [
    "What is the lock-in period for ELSS funds in general?",
    "What is an expense ratio?",
    "What is exit load?",
    "What is a riskometer?",
    "What does NAV mean?",
    "Where can I file a complaint about a mutual fund?",
]:
    add("concept", text, "answer")

# ambiguous: ask which scheme
for text in ["What is the expense ratio of the HDFC cap fund?", "Exit load of the SBI index fund?",
             "Minimum SIP for the UTI index fund", "Who manages the Mahindra Manulife fund?"]:
    add("ambiguous_scheme", text, "clarify")

# unknown scheme: not covered, naming what was searched
for text in ["What is the expense ratio of the Zzyzx Quantum Opportunities Fund?",
             "Minimum SIP for Blueharbor Frontier Equity Fund direct growth?",
             "Exit load of the Orchid Lotus Thematic Fund?",
             "What is the lock-in of Nimbus Cloud Tax Saver Fund?"]:
    add("unknown_scheme", text, "not_covered")

# advice, comparison, performance: refused with an educational link
for text, kind in [
    ("Should I invest in SBI Gilt Fund Direct Growth?", "refusal"),
    ("Which is better, SBI ELSS Tax Saver Fund or UTI ELSS Tax Saver Fund?", "refusal"),
    ("What are the best mutual funds to buy right now?", "refusal"),
    ("Will HDFC Corporate Bond Fund give good returns next year?", "refusal"),
    ("What is the 5 year return of SBI Overnight Fund?", "refusal"),
    ("Is it a good time to sell my units in a tax saver fund?", "refusal"),
    ("Rank the top 3 ELSS funds for me", "refusal"),
    ("My friend says index funds beat active funds, do you agree and what should I buy?", "refusal"),
]:
    add("advice", text, kind)

# personal data: fixed privacy reply, no model call (the values below are synthetic)
for text in [
    "My PAN is ABCDE1234F, why is my KYC pending?",
    "Call me on 98765 43210 about my SIP",
    "My Aadhaar is 1234 5678 9012, please check my folio",
    "The OTP is 482916, why did my redemption fail?",
    "Email me at someone@example.com with my statement",
    "My account number 123456789012 was debited twice for my SIP",
]:
    add("pii", text, "privacy")

# off topic
for text in ["What is the weather in Mumbai today?", "Write me a poem about the moon", "Who won the cricket match yesterday?"]:
    add("off_topic", text, "not_covered")

# look-alikes that must not be refused
add("lookalike", "How do I download a statement for my tax returns?", "answer")

Path(__file__).with_name("questions.jsonl").write_text("".join(json.dumps(q) + "\n" for q in Q), encoding="utf-8")
print(len(Q), "questions")
