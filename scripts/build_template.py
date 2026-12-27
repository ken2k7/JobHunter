"""Builds templates/resume_default.docx. Run: uv run python scripts/build_template.py

The template can also be edited in Word. Keep the words in {{ }} and {% %}, and save it as
.docx. This script starts again from the design in SPEC.md Section 14.3.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml.ns import nsdecls
from docx.oxml.parser import parse_xml
from docx.shared import Cm

TARGET = Path(__file__).resolve().parent.parent / "templates" / "resume_default.docx"
INK = "16211E"
ACCENT = "0B6153"

# One paragraph for each line: its style and its text. "{%p" removes its own paragraph.
CONTENT = [
    ("Title", "{{ name }}"),
    ("ContactDetails", "{{ contact }}"),
    ("Subtitle", "{{ headline }}"),
    ("Normal", "{%p if summary %}"),
    ("Heading1", "Summary"),
    ("Normal", "{{ summary }}"),
    ("Normal", "{%p endif %}"),
    ("Normal", "{%p if skills %}"),
    ("Heading1", "Key skills"),
    ("Normal", "{{ skills }}"),
    ("Normal", "{%p endif %}"),
    ("Normal", "{%p if experience %}"),
    ("Heading1", "Experience"),
    ("Normal", "{%p for job in experience %}"),
    ("Heading2", "{{ job.title }}"),
    ("PlaceAndDates", "{{ job.place }}"),
    ("Normal", "{%p for point in job.points %}"),
    ("ListBullet", "{{ point }}"),
    ("Normal", "{%p endfor %}"),
    ("Normal", "{%p endfor %}"),
    ("Normal", "{%p endif %}"),
    ("Normal", "{%p for section in sections %}"),
    ("Heading1", "{{ section.title }}"),
    ("Normal", "{%p for point in section.points %}"),
    ("ListBullet", "{{ point }}"),
    ("Normal", "{%p endfor %}"),
    ("Normal", "{%p endfor %}"),
    ("Normal", "{%p if education %}"),
    ("Heading1", "Education"),
    ("Normal", "{%p for item in education %}"),
    ("Heading2", "{{ item.title }}"),
    ("PlaceAndDates", "{{ item.place }}"),
    ("Normal", "{%p endfor %}"),
    ("Normal", "{%p endif %}"),
    ("Normal", "{%p if certifications %}"),
    ("Heading1", "Certifications"),
    ("Normal", "{%p for certificate in certifications %}"),
    ("ListBullet", "{{ certificate }}"),
    ("Normal", "{%p endfor %}"),
    ("Normal", "{%p endif %}"),
    ("Normal", "{%p if languages %}"),
    ("Heading1", "Languages"),
    ("Normal", "{{ languages }}"),
    ("Normal", "{%p endif %}"),
]


def paragraph_style(
    style_id: str,
    name: str,
    spacing: str,
    *,
    size: float = 11,
    bold: bool = False,
    before: str = "",
    after: str = "",
) -> str:
    """Word needs the settings of a paragraph in one order: ``before``, the spacing, ``after``."""
    look = f'<w:b/><w:bCs/><w:color w:val="{INK}"/>' if bold else ""
    half_points = int(size * 2)
    return f"""
<w:style w:type="paragraph" w:styleId="{style_id}">
  <w:name w:val="{name}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
  <w:pPr>{before}<w:spacing {spacing}/>{after}</w:pPr>
  <w:rPr>{look}<w:sz w:val="{half_points}"/><w:szCs w:val="{half_points}"/></w:rPr>
</w:style>"""


LINE = f'<w:bottom w:val="single" w:sz="8" w:space="6" w:color="{ACCENT}"/>'
KEEP = "<w:keepNext/><w:keepLines/>"
STYLES = f"""
<w:styles {nsdecls("w")}>
<w:docDefaults>
  <w:rPrDefault><w:rPr>
    <w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/>
    <w:sz w:val="22"/><w:szCs w:val="22"/>
    <w:lang w:val="en-GB" w:eastAsia="en-US" w:bidi="ar-SA"/>
  </w:rPr></w:rPrDefault>
  <w:pPrDefault><w:pPr>
    <w:spacing w:after="60" w:line="259" w:lineRule="auto"/>
  </w:pPr></w:pPrDefault>
</w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal">
  <w:name w:val="Normal"/><w:qFormat/>
</w:style>
<w:style w:type="character" w:default="1" w:styleId="DefaultParagraphFont">
  <w:name w:val="Default Paragraph Font"/><w:uiPriority w:val="1"/><w:semiHidden/>
</w:style>
{paragraph_style("Title", "Title", 'w:after="20"', size=14, bold=True, before=KEEP)}
{
    paragraph_style(
        "ContactDetails",
        "Contact details",
        'w:after="160"',
        before=f"<w:pBdr>{LINE}</w:pBdr>",
    )
}
{paragraph_style("Subtitle", "Subtitle", 'w:after="60"', size=12, bold=True)}
{
    paragraph_style(
        "Heading1",
        "heading 1",
        'w:before="200" w:after="40"',
        size=13,
        bold=True,
        before=KEEP,
        after='<w:outlineLvl w:val="0"/>',
    )
}
{
    paragraph_style(
        "Heading2",
        "heading 2",
        'w:before="100" w:after="0"',
        size=11.5,
        bold=True,
        before=KEEP,
        after='<w:outlineLvl w:val="1"/>',
    )
}
{paragraph_style("PlaceAndDates", "Place and dates", 'w:after="40"', before=KEEP)}
{
    paragraph_style(
        "ListBullet",
        "List Bullet",
        'w:after="30"',
        before='<w:numPr><w:numId w:val="1"/></w:numPr>',
        after='<w:ind w:left="340" w:hanging="255"/>',
    )
}
</w:styles>"""

NUMBERING = f"""
<w:numbering {nsdecls("w")}>
<w:abstractNum w:abstractNumId="0">
  <w:multiLevelType w:val="singleLevel"/>
  <w:lvl w:ilvl="0">
    <w:start w:val="1"/><w:numFmt w:val="bullet"/><w:pStyle w:val="ListBullet"/>
    <w:lvlText w:val="\u2022"/><w:lvlJc w:val="left"/>
    <w:pPr><w:tabs><w:tab w:val="num" w:pos="340"/></w:tabs>
      <w:ind w:left="340" w:hanging="255"/></w:pPr>
    <w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri" w:hint="default"/></w:rPr>
  </w:lvl>
</w:abstractNum>
<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
</w:numbering>"""

_MODE = 'w:uri="http://schemas.microsoft.com/office/word"'
SETTINGS = f"""
<w:settings {nsdecls("w")}>
  <w:zoom w:percent="100"/>
  <w:defaultTabStop w:val="720"/>
  <w:characterSpacingControl w:val="doNotCompress"/>
  <w:compat>
    <w:compatSetting w:name="compatibilityMode" {_MODE} w:val="15"/>
    <w:compatSetting w:name="overrideTableStyleFontSizeAndJustification" {_MODE} w:val="1"/>
    <w:compatSetting w:name="enableOpenTypeFeatures" {_MODE} w:val="1"/>
    <w:compatSetting w:name="doNotFlipMirrorIndents" {_MODE} w:val="1"/>
  </w:compat>
  <w:decimalSymbol w:val="."/>
  <w:listSeparator w:val=","/>
</w:settings>"""

APP = b"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">\
<Application>Microsoft Office Word</Application><AppVersion>16.0000</AppVersion></Properties>"""

#: Parts of the library's blank document that a resume does not need.
NOT_NEEDED = ("customXml", "stylesWithEffects", "webSettings", "fontTable", "theme", "thumbnail")


def replace_content(element: Any, xml: str) -> None:
    for child in list(element):
        element.remove(child)
    for child in list(parse_xml(xml)):
        element.append(child)


def build() -> None:
    document = Document()
    for owner in (document.part, document.part.package):
        for key, link in list(owner.rels.items()):
            if link.reltype.rsplit("/", 1)[-1] in NOT_NEEDED:
                del owner.rels[key]
            elif link.reltype.endswith("/extended-properties"):
                link.target_part._blob = APP
    replace_content(document.styles.element, STYLES)
    replace_content(document.part.numbering_part.element, NUMBERING)
    replace_content(document.settings.element, SETTINGS)

    [section] = document.sections
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2)
    section.top_margin = section.bottom_margin = Cm(2)
    for style, text in CONTENT:
        paragraph = document.add_paragraph(text)
        if style != "Normal":
            paragraph._p.get_or_add_pPr().insert(
                0, parse_xml(f'<w:pStyle {nsdecls("w")} w:val="{style}"/>')
            )

    properties = document.core_properties
    properties.author = properties.last_modified_by = properties.comments = ""
    properties.title = properties.keywords = properties.subject = ""
    properties.created = properties.modified = datetime(2026, 12, 26, tzinfo=UTC)
    TARGET.parent.mkdir(exist_ok=True)
    document.save(str(TARGET))


if __name__ == "__main__":
    build()
