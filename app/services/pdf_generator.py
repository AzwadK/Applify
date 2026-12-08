import io
from pathlib import Path
from xml.sax.saxutils import escape

import reportlab
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.schemas.cv import CVContent

FONTS_DIR = Path(__file__).resolve().parent.parent / "static" / "fonts"
_FONTS_REGISTERED = False
_REGULAR_FONT = "ApplifySans"
_BOLD_FONT = "ApplifySansBold"


def _ensure_fonts_registered() -> tuple[str, str]:
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return _REGULAR_FONT, _BOLD_FONT

    dejavu_reg = FONTS_DIR / "DejaVuSans.ttf"
    dejavu_bold = FONTS_DIR / "DejaVuSans-Bold.ttf"
    rl_fonts = Path(reportlab.__file__).resolve().parent / "fonts"
    reg_path = dejavu_reg if dejavu_reg.exists() and dejavu_reg.stat().st_size > 10000 else rl_fonts / "Vera.ttf"
    bold_path = dejavu_bold if dejavu_bold.exists() and dejavu_bold.stat().st_size > 10000 else rl_fonts / "VeraBd.ttf"

    pdfmetrics.registerFont(TTFont(_REGULAR_FONT, str(reg_path)))
    pdfmetrics.registerFont(TTFont(_BOLD_FONT, str(bold_path)))
    pdfmetrics.registerFontFamily(_REGULAR_FONT, normal=_REGULAR_FONT, bold=_BOLD_FONT)
    _FONTS_REGISTERED = True
    return _REGULAR_FONT, _BOLD_FONT


def _esc(val: str) -> str:
    return escape((val or "").strip())


def render_cv_pdf(cv: CVContent, template: str = "classic_ats") -> bytes:
    reg_font, bold_font = _ensure_fonts_registered()
    modern = template == "modern_clean"
    accent = colors.HexColor("#3730a3") if modern else colors.HexColor("#111827")
    rule_color = colors.HexColor("#6366f1") if modern else colors.HexColor("#334155")
    muted = colors.HexColor("#475569")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=letter,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.55 * inch,
        title=f"{cv.basics.full_name or 'Resume'} - CV",
    )
    styles = getSampleStyleSheet()
    name_style = ParagraphStyle(
        "CVName",
        parent=styles["Normal"],
        fontName=bold_font,
        fontSize=17 if modern else 16,
        leading=21,
        textColor=accent,
        spaceAfter=2,
    )
    headline_style = ParagraphStyle(
        "CVHeadline",
        parent=styles["Normal"],
        fontName=reg_font,
        fontSize=10,
        leading=13,
        textColor=muted,
        spaceAfter=4,
    )
    contact_style = ParagraphStyle(
        "CVContact",
        parent=styles["Normal"],
        fontName=reg_font,
        fontSize=8.8,
        leading=12,
        textColor=muted,
        spaceAfter=8,
    )
    section_style = ParagraphStyle(
        "CVSection",
        parent=styles["Normal"],
        fontName=bold_font,
        fontSize=9.8,
        leading=13,
        textColor=accent,
        spaceBefore=9,
        spaceAfter=2,
    )
    item_title_style = ParagraphStyle(
        "CVItemTitle",
        parent=styles["Normal"],
        fontName=bold_font,
        fontSize=9.5,
        leading=13,
        textColor=colors.HexColor("#0f172a"),
    )
    item_date_style = ParagraphStyle(
        "CVItemDate",
        parent=styles["Normal"],
        fontName=reg_font,
        fontSize=8.8,
        leading=12,
        textColor=muted,
        alignment=2,  # right
    )
    body_style = ParagraphStyle(
        "CVBody",
        parent=styles["Normal"],
        fontName=reg_font,
        fontSize=9.2,
        leading=13,
        textColor=colors.HexColor("#1e293b"),
        spaceAfter=3,
    )
    bullet_style = ParagraphStyle(
        "CVBullet",
        parent=body_style,
        leftIndent=12,
        firstLineIndent=-8,
        spaceAfter=2.2,
    )

    story = []
    if cv.basics.full_name:
        story.append(Paragraph(_esc(cv.basics.full_name), name_style))
    if cv.basics.headline:
        story.append(Paragraph(_esc(cv.basics.headline), headline_style))

    contact_parts = [p for p in [cv.basics.email, cv.basics.phone, cv.basics.location] if p and p.strip()]
    for lnk in cv.basics.links:
        if lnk.url.strip():
            lbl = lnk.label.strip()
            contact_parts.append(f"{lbl}: {lnk.url.strip()}" if lbl else lnk.url.strip())
    if contact_parts:
        story.append(Paragraph(_esc("  •  ".join(contact_parts)), contact_style))

    def add_section_heading(title: str) -> None:
        story.append(Paragraph(_esc(title.upper()), section_style))
        story.append(HRFlowable(width="100%", thickness=0.9 if modern else 0.7, color=rule_color, spaceAfter=5))

    def add_header_row(left_html: str, right_text: str) -> None:
        tbl = Table(
            [[Paragraph(left_html, item_title_style), Paragraph(_esc(right_text), item_date_style)]],
            colWidths=[doc.width * 0.72, doc.width * 0.28],
        )
        tbl.setStyle(
            TableStyle(
                [
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(tbl)

    if cv.summary.strip():
        add_section_heading("Summary")
        story.append(Paragraph(_esc(cv.summary), body_style))

    non_empty_skills = [g for g in cv.skills if g.items]
    if non_empty_skills:
        add_section_heading("Skills")
        for grp in non_empty_skills:
            cat = _esc(grp.category or "Skills")
            vals = _esc(", ".join(i.strip() for i in grp.items if i.strip()))
            story.append(Paragraph(f"<b>{cat}:</b> {vals}", body_style))

    if cv.experience:
        add_section_heading("Experience")
        for exp in cv.experience:
            role_part = _esc(exp.role)
            comp_part = f" — {_esc(exp.company)}" if exp.company.strip() else ""
            loc_part = f" ({_esc(exp.location)})" if exp.location.strip() else ""
            dates = " – ".join(p for p in [exp.start_date.strip(), exp.end_date.strip()] if p)
            add_header_row(f"{role_part}{comp_part}{loc_part}", dates)
            for b in exp.bullets:
                if b.strip():
                    story.append(Paragraph(f"• {_esc(b)}", bullet_style))
            story.append(Spacer(1, 3))

    if cv.projects:
        add_section_heading("Projects")
        for proj in cv.projects:
            tech = f" ({_esc(', '.join(proj.tech_stack))})" if proj.tech_stack else ""
            add_header_row(f"{_esc(proj.name)}{tech}", proj.url.strip())
            for b in proj.bullets:
                if b.strip():
                    story.append(Paragraph(f"• {_esc(b)}", bullet_style))
            story.append(Spacer(1, 3))

    if cv.education:
        add_section_heading("Education")
        for edu in cv.education:
            deg = " in ".join(p for p in [edu.degree.strip(), edu.field.strip()] if p)
            left = f"{_esc(edu.school)}" + (f" — {_esc(deg)}" if deg else "")
            dates = " – ".join(p for p in [edu.start_date.strip(), edu.end_date.strip()] if p)
            add_header_row(left, dates)
            if edu.details.strip():
                story.append(Paragraph(_esc(edu.details), body_style))

    if cv.certifications:
        add_section_heading("Certifications")
        for cert in cv.certifications:
            issuer = f" — {_esc(cert.issuer)}" if cert.issuer.strip() else ""
            date_str = f" ({_esc(cert.date)})" if cert.date.strip() else ""
            story.append(Paragraph(f"• <b>{_esc(cert.name)}</b>{issuer}{date_str}", bullet_style))

    if not story:
        story.append(Paragraph("Empty CV", body_style))

    doc.build(story)
    return buf.getvalue()
