import pytest

import server


class FakePage:
    def __init__(self, text=None, error=None):
        self.text, self.error = text, error

    def extract_text(self):
        if self.error:
            raise self.error
        return self.text


def fake_reader(pages):
    class Reader:
        def __init__(self, _stream):
            self.pages = pages

    return Reader


def test_one_page_pypdf_refuses_does_not_make_the_document_unreadable(monkeypatch):
    # BFE 7536: pypdf raised LimitReachedError on a page; the whole document was reported as "unreadable".
    pages = [FakePage("Seite eins"), FakePage(error=ValueError("Reached maximum number of tokens per stream.")), FakePage("Seite drei")]
    monkeypatch.setattr(server, "PdfReader", fake_reader(pages))
    text = server.extract_text(b"%PDF-1.5 not a real file", "https://x.org/a.pdf")
    assert "Seite eins" in text and "Seite drei" in text
    assert "--- Seite 2 ---" in text


def test_a_document_where_no_page_yields_text_still_goes_to_ocr(monkeypatch):
    pages = [FakePage(error=ValueError("boom")), FakePage(error=ValueError("boom"))]
    monkeypatch.setattr(server, "PdfReader", fake_reader(pages))
    with pytest.raises(RuntimeError, match="no extractable text"):
        server.extract_text(b"%PDF-1.5 not a real file", "https://x.org/a.pdf")
