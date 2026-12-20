from app.indexing import chunkers
from app.indexing.chunkers import MAX_TOKENS, MINIMUM, split_text
from app.indexing.embed import approx_tokens as count


def words(n, prefix="word"):
    return " ".join(f"{prefix}{i}" for i in range(n))


def help_rec(answer, question="How do I do X?"):
    return {"source_id": "help:a/b/x", "question": question, "answer": answer, "fetched_on": "2026-12-10", "topic": "mutual-funds"}


def doc_rec(sid, text, fmt="html", title="Some guide"):
    return {"source_id": sid, "title": title, "text": text, "format": fmt, "fetched_on": "2026-12-10"}


def test_short_help_article_is_one_chunk_with_question_and_answer():
    chunks = chunkers.chunk_help(help_rec("Tap cancel in the app."), count)
    assert len(chunks) == 1 and chunks[0].text == "How do I do X?\nTap cancel in the app."
    assert chunks[0].doc_type == "help" and chunks[0].topic == "mutual-funds"


def test_long_help_answer_splits_by_paragraph_and_repeats_question():
    answer = "\n\n".join(f"Paragraph {i} " + words(60) for i in range(12))
    chunks = chunkers.chunk_help(help_rec(answer), count)
    assert len(chunks) > 1
    assert all(c.text.startswith("How do I do X?\n") for c in chunks)
    assert all(count(c.embed_text) <= MAX_TOKENS for c in chunks)


def test_split_respects_maximum_and_overlaps_cut_sections():
    paragraphs = [f"Short line {i} " + words(8) + "." for i in range(120)]
    pieces = split_text("\n".join(paragraphs), count, budget=400)
    assert len(pieces) > 1 and all(count(p) <= 400 for p in pieces)
    assert any(pieces[i].splitlines()[0] in pieces[i - 1] for i in range(1, len(pieces)))  # overlap


def test_no_overlap_when_nothing_is_cut():
    assert split_text("Short passage.", count, budget=400) == ["Short passage."]


def test_tiny_piece_joins_neighbour():
    text = "\n".join([words(150, "a"), words(150, "b"), "tail words here"])
    pieces = split_text(text, count, budget=420)
    assert all(count(p) >= MINIMUM for p in pieces)


def test_long_single_sentence_is_cut_by_words_only_as_last_resort():
    pieces = split_text(words(1000), count, budget=200)
    assert all(count(p) <= 200 for p in pieces) and len(pieces) > 3


def test_long_table_split_by_rows_repeats_header():
    rows = ["Section | Amount"] + [f"Row {i} | {i * 100}" for i in range(200)]
    pieces = split_text("\n".join(rows), count, budget=120, overlap=0)
    assert len(pieces) > 2 and all(p.splitlines()[0] == "Section | Amount" for p in pieces)


def test_html_sections_by_heading_with_path():
    text = "# Guide\nIntro " + words(60) + "\n## Lock-in\nELSS has a lock-in of three years. " + words(60) + "\n## Tax\n" + words(60)
    chunks = chunkers.chunk_document(doc_rec("S01", text), count)
    headings = [c.heading for c in chunks]
    assert "Guide > Lock-in" in headings and "Guide > Tax" in headings
    assert next(c for c in chunks if c.heading == "Guide > Lock-in").text.startswith("ELSS has")


def test_small_neighbouring_sections_merge():
    text = "## A\nTiny one.\n## B\nTiny two.\n## C\n" + words(100)
    chunks = chunkers.chunk_document(doc_rec("S07", text), count)
    assert len(chunks) <= 2 and any("Tiny one." in c.text and "Tiny two." in c.text for c in chunks)


def test_pdf_pages_are_kept_as_page_numbers():
    text = "[[page 1]]\n" + words(80) + "\n\n[[page 2]]\n" + words(80, "z")
    chunks = chunkers.chunk_document(doc_rec("S05", text, "pdf"), count)
    assert [c.page for c in chunks] == [1, 2]


def test_faq_one_chunk_per_question_and_page():
    text = ("[[page 2]]\nIntro words " + words(50) + "\n1) What is a mutual fund?\n"
            "It pools money. " + words(40) + "\n\n[[page 3]]\n2) What is NAV and how is it\ncalculated?\nNAV is price per unit. " + words(40))
    chunks = chunkers.chunk_document(doc_rec("S02", text, "pdf"), count)
    qs = [c for c in chunks if c.heading.startswith("Question")]
    assert [c.heading for c in qs] == ["Question 1", "Question 2"]
    assert qs[1].text.startswith("What is NAV and how is it calculated?") and qs[1].page == 3
    assert qs[0].doc_type == "faq"


def test_kim_sections_by_numbered_headings_and_scheme_isin():
    text = ("[[page 1]]\nCover words " + words(30) + "\n[[page 2]]\n1. Name of Scheme\nAlpha Fund " + words(30)
            + "\n2. Load Structure\nExit load is 1% if redeemed within a year. " + words(30)
            + "\nA sentence that looks like a list item.\n")
    chunks = chunkers.chunk_document(doc_rec("S23", text, "pdf", "KIM - Alpha Fund"), count, scheme_isin="INF000A00001")
    assert {c.heading for c in chunks} >= {"1. Name of Scheme", "2. Load Structure"}
    assert all(c.doc_type == "kim" and c.scheme_isin == "INF000A00001" for c in chunks)
    assert next(c for c in chunks if c.heading.startswith("2.")).page == 2


def test_chunk_ids_are_unique_and_hash_covers_context_line():
    text = "## Same\n" + words(60) + "\n## Same\n" + words(60, "q")
    chunks = chunkers.chunk_document(doc_rec("S08", text), count)
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    a = chunkers.Chunk("S1", "guide", "Title A", "H", "same text", "d")
    b = chunkers.Chunk("S1", "guide", "Title B", "H", "same text", "d")
    assert a.content_hash != b.content_hash and a.embed_text == "Title A > H\nsame text"
