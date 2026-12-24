"""Additional parser isolation and boundary acceptance tests."""

import hashlib

import pytest

from subaru_mcp.registry.romraider import RomRaiderParseError, parse_romraider

PARAM = (
    '<parameter id="P70" name="Example" ecubyteindex="55" ecubit="4">'
    '<address>0xD9</address><conversions><conversion units="count" expr="x"/>'
    "</conversions></parameter>"
)


def document(param: str = PARAM, *, prefix: str = "", extra: str = "") -> bytes:
    return (
        prefix
        + '<logger><protocols><protocol id="SSM"><parameters>'
        + param
        + "</parameters></protocol>"
        + extra
        + "</protocols></logger>"
    ).encode()


def parse(xml: bytes):
    return parse_romraider(xml, source="qa.xml")


def test_protocol_isolation():
    extra = '<protocol id="OBD"><parameters><parameter/></parameters></protocol>'
    assert len(parse(document(extra=extra))) == 1


def test_derived_exclusion():
    derived = '<parameter id="P99"><depends><ref>P70</ref></depends></parameter>'
    assert len(parse(document(PARAM + derived))) == 1


def test_mixed_dependency_rejected():
    with pytest.raises(RomRaiderParseError):
        parse(document(PARAM.replace("</parameter>", "<depends/></parameter>")))


def test_dtd_default_not_used():
    prefix = '<!DOCTYPE logger [<!ATTLIST parameter name CDATA "Injected">]>'
    with pytest.raises(RomRaiderParseError):
        parse(document(PARAM.replace(' name="Example"', ""), prefix=prefix))


def test_external_dtd_not_loaded(tmp_path, monkeypatch):
    (tmp_path / "logger.dtd").write_text(
        '<!ENTITY forbidden "loaded">', encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    prefix = '<!DOCTYPE logger SYSTEM "logger.dtd">'
    assert len(parse(document(prefix=prefix))) == 1
    with pytest.raises(RomRaiderParseError):
        parse(document(PARAM.replace("Example", "&forbidden;"), prefix=prefix))


@pytest.mark.parametrize(
    "prefix",
    [
        '<!DOCTYPE logger PUBLIC "public" "logger.dtd">',
        "<!DOCTYPE other>",
        '<!DOCTYPE logger [<!ENTITY % p "<!ELEMENT logger ANY>">%p;]>',
    ],
)
def test_forbidden_declarations(prefix):
    with pytest.raises(RomRaiderParseError):
        parse(document(prefix=prefix))


def test_exact_size_limit():
    xml = document()
    xml += b" " * (16 * 1024 * 1024 - len(xml))
    assert parse(xml)[0].sha256 == hashlib.sha256(xml).hexdigest()


def test_depth_boundary():
    xml = document().replace(b"</logger>", b"<a>" * 63 + b"</a>" * 63 + b"</logger>")
    assert len(parse(xml)) == 1


def test_element_boundary():
    # The fixture contains eight elements before adding the siblings.
    xml = document().replace(b"</logger>", b"<a/>" * (500_000 - 8) + b"</logger>")
    assert len(parse(xml)) == 1


def test_repeatability_and_exact_provenance():
    xml = document()
    assert parse(xml) == parse(xml)
    assert parse(xml)[0].sha256 != parse(b"\xef\xbb\xbf" + xml)[0].sha256


def test_conversion_variants():
    param = PARAM.replace(
        "</conversions>", '<conversion units="other" expr="x+1"/></conversions>'
    )
    assert [c.expression for c in parse(document(param))[0].conversions] == ["x", "x+1"]
