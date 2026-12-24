"""RED acceptance tests for RR-001 through RR-006."""

import hashlib
from dataclasses import FrozenInstanceError

import pytest

from subaru_mcp.registry.model import Capability
from subaru_mcp.registry.romraider import (
    RomRaiderAddress,
    RomRaiderConversion,
    RomRaiderParseError,
    parse_romraider,
)

PARAM = (
    '<parameter id="P70" name="Cylinder four" desc="Example" '
    'ecubyteindex="55" ecubit="4" target="1">'
    "<address>0x0000D9</address><conversions>"
    '<conversion units="count" expr="x"/></conversions></parameter>'
)


def document(parameters: str = PARAM, prefix: str = "") -> bytes:
    return (
        prefix
        + '<logger><protocols><protocol id="SSM"><parameters>'
        + parameters
        + "</parameters></protocol></protocols></logger>"
    ).encode()


def parse(xml: bytes):
    return parse_romraider(xml, source="synthetic.xml")


def test_metadata_and_provenance():
    xml = document()
    (p,) = parse(xml)
    assert (p.id, p.name, p.description, p.target) == (
        "P70",
        "Cylinder four",
        "Example",
        "1",
    )
    assert p.capability == Capability(55, 4)
    assert p.addresses == (RomRaiderAddress(0xD9, 1, None),)
    assert p.conversions == (RomRaiderConversion("count", "x", None, None, False),)
    assert p.source == "synthetic.xml"
    assert p.sha256 == hashlib.sha256(xml).hexdigest()
    with pytest.raises(FrozenInstanceError):
        p.name = "changed"  # type: ignore[misc]


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        "\ufeff",
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE logger SYSTEM "logger.dtd">',
        '<!DOCTYPE logger SYSTEM "logger.dtd" []>',
        "<!DOCTYPE logger [<!ELEMENT logger ANY>]>",
    ],
)
def test_allowed_document_forms(prefix: str):
    assert len(parse(document(prefix=prefix))) == 1


def test_address_order_and_storage():
    param = PARAM.replace(
        "<address>0x0000D9</address>",
        '<address length="2">0x0000D9</address><address bit="3">0x0000CE</address>',
    ).replace('expr="x"', 'expr="x" storagetype="uint16" endian="big"')
    (p,) = parse(document(param))
    assert p.addresses == (
        RomRaiderAddress(0xD9, 2, None),
        RomRaiderAddress(0xCE, 1, 3),
    )
    assert p.conversions[0].storage_type == "uint16"
    assert p.conversions[0].endian == "big"


def test_order_and_opaque_expression():
    second = PARAM.replace('id="P70"', 'id="P63"').replace(
        'expr="x"', 'expr="unknown(x)"'
    )
    result = parse(document(PARAM + second))
    assert tuple(p.id for p in result) == ("P70", "P63")
    assert result[1].conversions[0].expression == "unknown(x)"


@pytest.mark.parametrize(
    "xml",
    [
        b"<logger>",
        b"<other/>",
        b"<logger/>",
        b"\xff",
        b"",
        document().decode().encode("utf-16"),
        document(prefix='<?xml version="1.0" encoding="ISO-8859-1"?>'),
        document(PARAM + PARAM),
        document(PARAM.replace('name="Cylinder four" ', "")),
        document(PARAM.replace('ecubit="4"', 'ecubit="8"')),
        document(PARAM.replace('ecubyteindex="55"', 'ecubyteindex="7"')),
        document(PARAM.replace('ecubyteindex="55"', 'ecubyteindex="254"')),
        document(PARAM.replace("0x0000D9", "0x1000000")),
        document(PARAM.replace("0x0000D9", "invalid")),
        document(PARAM.replace("<address>", '<address length="0">')),
        document(PARAM.replace("<address>0x0000D9", '<address length="2">0xFFFFFF')),
        document(
            prefix='<!DOCTYPE logger SYSTEM "https://example.invalid/logger.dtd">'
        ),
        document(prefix='<!DOCTYPE logger [<!ENTITY bad "value">]>'),
        document(prefix='<!DOCTYPE logger [<!ENTITY bad SYSTEM "file:///secret">]>'),
        document(prefix='<!DOCTYPE logger [<!ENTITY % bad SYSTEM "file:///secret">]>'),
        document().replace(
            b"<logger>",
            b'<logger xmlns:xi="http://www.w3.org/2001/XInclude"><xi:include href="file:///secret"/>',
        ),
        document().replace(b"</logger>", b"<a>" * 64 + b"</a>" * 64 + b"</logger>"),
    ],
)
def test_rejected_xml(xml: bytes):
    with pytest.raises(RomRaiderParseError):
        parse(xml)


@pytest.mark.parametrize("source", ["", " "])
def test_invalid_source(source: str):
    with pytest.raises(RomRaiderParseError):
        parse_romraider(document(), source=source)


def test_size_limit():
    with pytest.raises(RomRaiderParseError):
        parse(document() + b" " * (16 * 1024 * 1024))


def test_element_limit():
    xml = document().replace(b"</logger>", b"<a/>" * 500_000 + b"</logger>")
    with pytest.raises(RomRaiderParseError):
        parse(xml)
