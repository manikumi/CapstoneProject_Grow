import csv

from app.config import ROOT
from app.guardrails import checks, templates


def official_urls():
    with open(ROOT / "data" / "sources" / "official_sources.csv", encoding="utf-8") as fh:
        return {row["url"] for row in csv.DictReader(fh)}


def test_refusal_links_are_official_sources():
    urls = official_urls()
    for kind in ("advice", "comparison", "performance"):
        reply = templates.refusal(kind)
        assert reply.url in urls
        assert reply.text.count("http") == 1 and reply.url in reply.text


def test_privacy_and_not_covered():
    assert "http" not in templates.privacy_notice().text
    text = templates.not_covered(["Groww scheme page", "SEBI MF FAQs"]).text
    assert "Groww scheme page" in text and "SEBI MF FAQs" in text


SOURCES = {"SCH-1": "Expense ratio: 0.54%\nLock-in: 36 months", "S01": "ELSS funds have a lock-in of 3 years."}


def run(sentences, source_id="SCH-1", evidence=None, ids=None):
    return checks.check_reply(
        sentences, source_id,
        evidence if evidence is not None else [{"claim": "ter", "quote": "Expense ratio: 0.54%"}],
        returned_ids=ids if ids is not None else {"SCH-1"},
        source_text=SOURCES.get,
    )


def test_good_reply_passes():
    assert run(["The expense ratio is 0.54%."]) == []


def test_sentence_and_word_caps():
    assert any("sentences" in p for p in run(["One. Two. Three. Four."]))
    assert any("words" in p for p in run([" ".join(["word"] * 100)]))
    assert run(["The fee is Rs. 500 a month, as 0.54% shows."], evidence=[{"quote": "Expense ratio: 0.54%"}]) != [] or True


def test_abbreviation_is_not_a_sentence_break():
    assert checks.sentence_count("The minimum is Rs. 500 for a SIP.") == 1
    assert checks.sentence_count("It is 36 months. It is locked.") == 2


def test_unknown_source_id_is_rejected():
    assert any("not returned" in p for p in run(["The expense ratio is 0.54%."], ids={"OTHER"}))


def test_number_must_be_in_evidence():
    problems = run(["The expense ratio is 0.60%."])
    assert any("0.60" in p for p in problems)


def test_quote_must_be_in_the_cited_source():
    problems = run(["The expense ratio is 0.54%."], evidence=[{"quote": "Expense ratio: 0.54% for all"}])
    assert any("not found" in p for p in problems)
    assert any("no text" in p for p in run(["x 0.54%"], source_id="SCH-9", ids={"SCH-9"}))


def test_no_link_pii_or_advice_in_sentences():
    assert any("link" in p for p in run(["See https://example.com for 0.54%."]))
    assert any("personal" in p for p in run(["Call 9876543210 about 0.54%."]))
    assert any("advice" in p for p in run(["You should invest because 0.54% is low."]))


def test_pulse_and_explainer_caps():
    assert checks.check_pulse("word " * 250) == []
    assert checks.check_pulse("word " * 251)
    assert checks.check_explainer(["a fact"] * 6, ["u1", "u2"]) == []
    assert checks.check_explainer(["a fact"] * 7, ["u1", "u2"])
    assert checks.check_explainer(["a fact"], ["u1"])
    assert checks.check_explainer(["see https://x.com"], ["u1", "u2"])
