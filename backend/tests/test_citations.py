import pytest

from app.rag.citations import cited_indexes, keep_cited


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("No citations here.", set()),
        ("Per the handbook [1], and [3].", {1, 3}),
        ("Adjacent [2][3] and grouped [4, 6].", {2, 3, 4, 6}),
        ("A range [1-3] and an en dash range [5–6]; mixed [7; 9].", {1, 2, 3, 5, 6, 7, 9}),
        ("Not citations: a list [a, b], a link [text](url), an array [1, x].", set()),
        ("Absurd range [1-100000] is ignored.", set()),
    ],
)
def test_cited_indexes(text: str, expected: set[int]) -> None:
    assert cited_indexes(text) == expected


def test_keep_cited_keeps_original_numbers() -> None:
    sources = [{"index": i, "filename": f"f{i}"} for i in range(1, 6)]
    assert keep_cited("See [2] and [4].", sources) == [sources[1], sources[3]]
