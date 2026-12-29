"""Signatures drawn on a page and sent as SVG."""
from defusedxml.ElementTree import fromstring as defused_fromstring
from defusedxml.common import DefusedXmlException
import xml.etree.ElementTree as ET


SIGNATURE_SVG_MAX_LENGTH = 50000
SVG_NAMESPACE = 'http://www.w3.org/2000/svg'

# Everything signature_pad's toSVG() emits, and nothing else. A list of
# forbidden strings always misses an event attribute (onbegin, onmouseover,
# onclick, ...) or an encoded javascript: URL.
SIGNATURE_SVG_ALLOWED_ELEMENTS = {
    'svg': {'viewbox', 'width', 'height'},
    'g': {'fill', 'stroke', 'stroke-width', 'transform'},
    'path': {
        'd', 'fill', 'stroke', 'stroke-width',
        'stroke-linecap', 'stroke-linejoin', 'stroke-opacity',
    },
    'polyline': {
        'points', 'fill', 'stroke', 'stroke-width',
        'stroke-linecap', 'stroke-linejoin',
    },
    'line': {'x1', 'y1', 'x2', 'y2', 'stroke', 'stroke-width', 'stroke-linecap'},
    'circle': {'cx', 'cy', 'r', 'fill', 'stroke', 'stroke-width'},
    'rect': {'x', 'y', 'width', 'height', 'fill', 'stroke', 'stroke-width'},
}


def _local_tag_name(tag):
    """Return the tag name without its ``{namespace}`` prefix, lowercased."""
    if not isinstance(tag, str):
        # Comments and processing instructions carry a callable as their tag.
        return None
    return tag.rsplit('}', 1)[-1].lower()


def _sanitize_signature_element(element):
    """Rebuild one element with only whitelisted children and attributes."""
    name = _local_tag_name(element.tag)
    if name is None:
        return None
    allowed_attributes = SIGNATURE_SVG_ALLOWED_ELEMENTS.get(name)
    if allowed_attributes is None:
        raise ValueError('signature_svg contains unsafe content')

    clean = ET.Element(f'{{{SVG_NAMESPACE}}}{name}')
    for attribute, value in element.attrib.items():
        if attribute.lower().startswith('on'):
            raise ValueError('signature_svg contains unsafe content')
        # Namespaced attributes (xlink:href and friends) never survive: they
        # are the classic carrier for javascript: URLs inside SVG.
        if '}' in attribute or ':' in attribute:
            continue
        if attribute.lower() in allowed_attributes:
            clean.set(attribute, value)

    for child in element:
        clean_child = _sanitize_signature_element(child)
        if clean_child is not None:
            clean.append(clean_child)

    return clean


def sanitize_signature_svg(signature_svg):
    """Validate an SVG signature and return a rebuilt, whitelisted copy."""
    if signature_svg is None:
        return None
    if not isinstance(signature_svg, str):
        raise ValueError('signature_svg must be a string')

    signature_svg = signature_svg.strip()
    if not signature_svg:
        return None
    if len(signature_svg) > SIGNATURE_SVG_MAX_LENGTH:
        raise ValueError('signature_svg is too large')

    try:
        # defusedxml refuses entity expansion, so a signature cannot smuggle in
        # an XXE payload or a billion-laughs bomb.
        root = defused_fromstring(signature_svg)
    except DefusedXmlException as e:
        raise ValueError('signature_svg contains unsafe XML') from e
    except ET.ParseError as e:
        raise ValueError('signature_svg is not valid XML') from e

    if _local_tag_name(root.tag) != 'svg':
        raise ValueError('signature_svg root element must be <svg>')

    clean_root = _sanitize_signature_element(root)
    if clean_root is None:
        raise ValueError('signature_svg root element must be <svg>')

    ET.register_namespace('', SVG_NAMESPACE)
    return ET.tostring(clean_root, encoding='unicode')
