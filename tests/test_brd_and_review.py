import io

import pytest

from agentcoder.brd import BRDError, extract_text


def test_markdown_and_html():
    assert extract_text("brd.md", b"# Title\nSome requirement text") == "# Title\nSome requirement text"
    html = b"<html><head><style>x{}</style></head><body><h1>Title</h1><p>Totals &amp; counts per region</p><script>evil()</script></body></html>"
    text = extract_text("brd.html", html)
    assert "Title" in text and "Totals & counts per region" in text and "evil" not in text


def test_docx():
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_heading("Invoice reconciliation", level=1)
    document.add_paragraph("Match invoices to payments.")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Field", "Invoice number"
    buffer = io.BytesIO()
    document.save(buffer)
    text = extract_text("brd.docx", buffer.getvalue())
    assert "Invoice reconciliation" in text and "Match invoices" in text and "Invoice number" in text


@pytest.mark.parametrize("name,data", [("empty.md", b"   "), ("image.png", b"\x89PNG"), ("bad.pdf", b"not a pdf")])
def test_rejected_inputs(name, data):
    with pytest.raises(BRDError):
        extract_text(name, data)
