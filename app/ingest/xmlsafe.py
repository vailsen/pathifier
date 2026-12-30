from pathlib import Path

from lxml import etree

from app.i18n import tr
from app.ingest.models import ParseError

# user files: no entity expansion, no network, no DTD loading
PARSER = etree.XMLParser(
    resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False, remove_comments=True
)


def parse_xml(source: Path | bytes) -> etree._Element:
    try:
        if isinstance(source, bytes):
            return etree.fromstring(source, PARSER)
        return etree.parse(str(source), PARSER).getroot()
    except etree.XMLSyntaxError as e:
        raise ParseError(tr("Ungültiges XML: {0}", e)) from e


def local(tag: object) -> str:
    """Tag name without namespace (``{ns}trkpt`` -> ``trkpt``)."""
    return etree.QName(tag).localname if isinstance(tag, str) else ""


def child_text(el: etree._Element, name: str) -> str | None:
    for child in el:
        if local(child.tag) == name:
            text = (child.text or "").strip()
            return text or None
    return None
