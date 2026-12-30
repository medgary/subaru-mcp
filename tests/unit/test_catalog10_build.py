import pytest

from subaru_mcp.catalog.model import demo


def test_inventory():
    assert len(demo().entries) == 27


@pytest.mark.parametrize(
    "data",
    [
        b"{}",
        b'{"schema":"subaru-catalog/1","extra":[],"extra":[]}',
        b"NaN",
        b"[]",
        b"null",
        b'{"schema":"subaru-catalog/1","extra":[true]}',
        b'{"schema":"subaru-catalog/1","extra":[1,1]}',
    ],
)
def test_invalid(data):
    with pytest.raises(ValueError, match="invalid_argument"):
        demo(data)


def test_order():
    def build(ids):
        return demo(('{"schema":"subaru-catalog/1","extra":' + ids + "}").encode())

    assert build("[1,2]").version == build("[2,1]").version != build("[1]").version
