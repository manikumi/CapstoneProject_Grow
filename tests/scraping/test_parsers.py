import json
import shutil

import pytest

from app.scraping import parsers
from app.scraping.parsers import NoAnswer, FORBIDDEN_FIELDS, SCHEME_FIELDS


def help_page(slug, answer_html, answer_text=None, title="Can I do X? | Groww"):
    record = {"questionId": slug, "answerText": answer_text, "answerHtml": answer_html}
    return (f"<html><head><title>{title}</title></head><body><script>"
            f'{{"a":1,"data":{json.dumps(record)},"questionId":"{slug}"}}'
            "</script></body></html>")


def scheme_page(**extra):
    data = {k: None for k in SCHEME_FIELDS}
    data.update(scheme_name="Alpha Fund Direct Growth", isin="INF000A00001",
                expense_ratio="0.5%", return_stats=[{"risk": "Very High", "return1y": 12.3}],
                **extra)
    nxt = {"props": {"pageProps": {"mfServerSideData": data}}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(nxt)}</script>'


def test_help_answer_with_list():
    page = help_page("x", "<p>Steps:</p><ul><li>Open app</li><li>Tap pay</li></ul>")
    out = parsers.parse_help(page, "https://groww.in/help/a/b/x")
    assert out["question"] == "Can I do X?"
    assert out["answer"] == "Steps:\n- Open app\n- Tap pay"


def test_help_falls_back_to_answer_text_when_html_is_blank():
    page = help_page("x", "<p><br></p>", answer_text="Yes, you can.")
    assert parsers.parse_help(page, "https://groww.in/help/a/b/x")["answer"] == "Yes, you can."


def test_help_shell_page_is_reported_as_no_answer():
    page = "<html><title>Help &amp; Support</title></html>"
    with pytest.raises(NoAnswer, match="empty help shell"):
        parsers.parse_help(page, "https://groww.in/help/a/b/x")


def test_help_slug_ending_in_dashes():
    page = help_page("why--17", "<span>Because.</span>")
    assert parsers.parse_help(page, "https://groww.in/help/a/b/why--17")["answer"] == "Because."


def test_help_pii_is_redacted():
    page = help_page("x", "<p>Call 9876543210 or quote ABCDE1234F.</p>")
    answer = parsers.parse_help(page, "https://groww.in/help/a/b/x")["answer"]
    assert "9876543210" not in answer and "ABCDE1234F" not in answer
    assert "[PHONE]" in answer and "[PAN]" in answer


def test_scheme_keeps_whitelist_and_risk_only():
    record = parsers.parse_scheme(scheme_page())
    assert set(record) == set(SCHEME_FIELDS) | {"riskometer"}
    assert record["riskometer"] == "Very High"
    assert not FORBIDDEN_FIELDS & set(record)
    assert "12.3" not in json.dumps(record)


def test_scheme_without_data_raises():
    with pytest.raises(NoAnswer):
        parsers.parse_scheme("<html>nothing</html>")


def test_html_document_marks_headings_and_skips_furniture():
    html = ("<nav>Menu</nav><h1>Title</h1><p>Intro</p><h2>Part</h2>"
            "<table><tr><td>A</td><td>B</td></tr></table><footer>Foot</footer>")
    text = parsers.parse_document(html.encode(), "text/html")["text"]
    assert text.splitlines() == ["# Title", "Intro", "## Part", "A | B"]


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler not installed")
def test_pdf_keeps_page_breaks(tmp_path):
    def pdf(pages):  # minimal PDF with one text line per page
        objs, kids = [], []
        for i, t in enumerate(pages):
            kids.append(f"{4 + 2 * i} 0 R")
        objs.append("<< /Type /Catalog /Pages 2 0 R >>")
        objs.append(f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>")
        objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
        for i, t in enumerate(pages):
            stream = f"BT /F1 12 Tf 50 700 Td ({t}) Tj ET"
            objs.append(f"<< /Type /Page /Parent 2 0 R /Contents {5 + 2 * i} 0 R "
                        "/Resources << /Font << /F1 3 0 R >> >> /MediaBox [0 0 600 800] >>")
            objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        out, offsets = "%PDF-1.4\n", []
        for n, o in enumerate(objs, 1):
            offsets.append(len(out)); out += f"{n} 0 obj\n{o}\nendobj\n"
        x = len(out)
        out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n"
        out += "".join(f"{o:010d} 00000 n \n" for o in offsets)
        out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF"
        return out.encode()

    text = parsers.parse_document(pdf(["First page", "Second page"]), "application/pdf")["text"]
    assert "[[page 1]]" in text and "[[page 2]]" in text
    assert text.index("First page") < text.index("[[page 2]]") < text.index("Second page")
