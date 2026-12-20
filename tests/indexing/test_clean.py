import pytest

from app.indexing import clean


def c(text, fmt="html"):
    return clean.clean_text(text, fmt)


def test_unicode_and_spaces_normalised_line_breaks_kept():
    assert c("A  ﬁne   day\nsecond line") == "A fine day\nsecond line"


def test_menu_and_page_numbers_removed():
    out = c("Home\nMenu\nReal text here\nPage 3 of 10\n12\nAccept all cookies")
    assert out == "Real text here"


BODIES = ["alpha facts about loads", "beta notes on minimums", "gamma rules for plans",
          "delta text on benchmarks", "epsilon remarks on risk", "zeta details of managers"]


def test_repeated_pdf_header_and_footer_removed():
    pages = "".join(f"[[page {n}]]\nACME Fund KIM - confidential {n}\n" + BODIES[n - 1] + "\nFooter line\n" for n in range(1, 7))
    out = c(pages, "pdf")
    assert "confidential" not in out and "Footer line" not in out
    assert "gamma rules for plans" in out and "[[page 3]]" in out


def test_pii_redacted_including_email():
    out = c("Mail me at someone@example.com or call 9876543210, PAN ABCDE1234F.")
    assert "someone@example.com" not in out and "9876543210" not in out and "ABCDE1234F" not in out


@pytest.mark.parametrize("text", [
    "The fund gave returns of 12.5% over 3 years.", "1 year return 8%", "The fund returned 14.2% in the last year.", "It delivered 9% over three years.", "CAGR since launch is high",
    "Past performance may or may not be sustained in future."])
def test_performance_passages_removed(text):
    assert c("Keep this line.\n" + text) == "Keep this line."


@pytest.mark.parametrize("text", [
    "ELSS has at least 80% in equity and a lock-in of three years, with potential returns.",
    "You can file tax returns using the capital gains statement. Exit load is 1%.",
    "Benchmark: NIFTY 100 Total Returns Index. Exit load 1%.",
    "Fund aims at outperforming a benchmark index."])
def test_facts_that_mention_returns_are_kept(text):
    assert c(text) == text


def test_pdf_paragraph_with_performance_dropped_whole():
    text = "[[page 1]]\nExit load is 1%.\n\nThe scheme gave returns of 10% last year\nand more lines.\n\nMinimum SIP is 500."
    out = c(text, "pdf")
    assert "gave returns" not in out and "more lines" not in out and "Minimum SIP" in out


def test_table_rows_use_pipes():
    assert c("Name      Value\nLoad      1%", "pdf") == "Name | Value\nLoad | 1%"


def test_dedupe_keeps_first():
    keep = clean.dedupe([("a", "Same text"), ("b", "same   TEXT"), ("c", "other")])
    assert keep == [0, 2]
