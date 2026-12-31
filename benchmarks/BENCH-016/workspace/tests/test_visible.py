import io

import pytest

from models import DeadLetter, RawRecord
from reader import iter_jsonl, iter_csv
from transformer import Transformer
from pipeline import Pipeline


def test_field_names_and_errors_must_be_nonempty_strings():
    for invalid in ("", 1):
        with pytest.raises(ValueError):
            Transformer({invalid: "str"})
        with pytest.raises(ValueError):
            DeadLetter(1, invalid, None)
        with pytest.raises(ValueError):
            RawRecord(1, None, invalid)
    assert RawRecord(1).error is None
    with pytest.raises(ValueError):
        DeadLetter(1, None, None)
    clean, error = Transformer({"name": "str", "n": "int"}).transform(
        {"name": "", "n": " -2 "}
    )
    assert (clean, error) == ({"name": "", "n": -2}, None)


def test_jsonl_smoke():
    stream = io.StringIO('{"name": "a", "count": "3"}\n')
    result = Pipeline(Transformer({"name": "str", "count": "int"})).run(iter_jsonl(stream))
    assert result.summary.processed == 1
    assert result.rows[0] == {"name": "a", "count": 3}


def test_csv_smoke():
    stream = io.StringIO("name,count\na,2\n")
    result = Pipeline(Transformer({"name": "str", "count": "int"})).run(iter_csv(stream))
    assert result.rows[0]["count"] == 2
