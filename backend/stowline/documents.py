"""Printable documents (PDF) in one shared, brandable layout: purchase orders, invoices and credit notes,
delivery slips, delivery receipts, pick lists, count sheets, and barcode labels."""

import base64
import io
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from fpdf import FPDF

from stowline import barcodes
from stowline.models import AppSettings
from stowline.presets import SEPARATORS

FONTS = Path(__file__).parent / "fonts"
GREY = (110, 120, 130)
LINE = (215, 221, 227)


def _rgb(hexcolor: str) -> tuple[int, int, int]:
    h = (hexcolor or "#2f5bea").lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


class Fmt:
    """Numbers, money and dates the way the company set them up."""

    def __init__(self, s: AppSettings, decimals: dict[str, int] | None = None):
        self.thousands, self.decimal = SEPARATORS.get((s.locale or "en").split("-")[0], (",", "."))
        self.date_format = s.date_format or "YYYY-MM-DD"
        self.decimals = decimals or {}

    def number(self, v, places: int = 2) -> str:
        if v is None:
            return ""
        q = f"{Decimal(str(v)):,.{places}f}"
        return q.replace(",", "\x00").replace(".", self.decimal).replace("\x00", self.thousands)

    def qty(self, v) -> str:
        if v is None:
            return ""
        d = Decimal(str(v)).normalize()
        places = max(0, -d.as_tuple().exponent)
        return self.number(d, min(places, 4))

    def money(self, v, cur: str) -> str:
        return f"{cur} {self.number(v, self.decimals.get(cur, 2))}"

    def date(self, d) -> str:
        if d is None:
            return ""
        if isinstance(d, str):
            d = date.fromisoformat(d[:10])
        if isinstance(d, datetime):
            d = d.date()
        return (self.date_format.replace("YYYY", f"{d.year:04d}").replace("MM", f"{d.month:02d}").replace("DD", f"{d.day:02d}"))


class Doc(FPDF):
    """Page with the company header and a footer. Every document type uses this."""

    def __init__(self, s: AppSettings, title: str, number: str | None, *, draft: bool = False, fmt: Fmt | None = None,
                 paper: str | None = None):
        letter = (s.country or "") in ("US", "CA", "MX", "PH") if paper is None else paper == "letter"
        super().__init__(format="letter" if letter else "A4", unit="mm")
        self.s, self.title_text, self.number, self.draft = s, title, number, draft
        self.fmt = fmt or Fmt(s)
        self.brand = _rgb(s.brand_color)
        self.add_font("DejaVu", "", str(FONTS / "DejaVuSans.ttf"))
        self.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
        self.set_auto_page_break(True, margin=22)
        self.set_margins(15, 15, 15)
        self.alias_nb_pages()
        self.set_title(f"{title} {number or ''}".strip())
        self.set_author(s.company_name)
        self.set_creator("Stowline")
        self.add_page()

    # -- frame
    def header(self):
        s = self
        top = 12
        x = s.l_margin
        if self.s.logo_data:
            try:
                raw = base64.b64decode(self.s.logo_data.split(",", 1)[1])
                self.image(io.BytesIO(raw), x=x, y=top, h=16)
                x += 0  # logo sits above the company lines
                top += 18
            except Exception:  # a broken logo never stops a document
                pass
        self.set_xy(s.l_margin, top)
        self.set_font("DejaVu", "B", 12)
        self.set_text_color(23, 33, 43)
        self.cell(105, 6, self.s.company_name, new_x="LMARGIN", new_y="NEXT")
        self.set_font("DejaVu", "", 8)
        self.set_text_color(*GREY)
        lines = []
        if self.s.legal_name and self.s.legal_name != self.s.company_name:
            lines.append(self.s.legal_name)
        lines += [ln for ln in (self.s.address or "").splitlines() if ln.strip()]
        if self.s.tax_id:
            lines.append(f"{self.s.tax_id_label}: {self.s.tax_id}")
        contact = " · ".join(x for x in (self.s.phone, self.s.email, self.s.website) if x)
        if contact:
            lines.append(contact)
        for ln in lines:
            self.cell(105, 4, ln, new_x="LMARGIN", new_y="NEXT")
        left_bottom = self.get_y()
        # title block, right
        self.set_xy(self.w - self.r_margin - 80, 12)
        self.set_font("DejaVu", "B", 17)
        self.set_text_color(*self.brand)
        self.cell(80, 8, self.title_text.upper(), align="R", new_x="LEFT", new_y="NEXT")
        if self.number:
            self.set_font("DejaVu", "B", 10)
            self.set_text_color(23, 33, 43)
            self.cell(80, 5, self.number, align="R", new_x="LEFT", new_y="NEXT")
        self.title_bottom = self.get_y()
        y = max(left_bottom, self.title_bottom) + 2
        self.set_draw_color(*self.brand)
        self.set_line_width(0.6)
        self.line(self.l_margin, y, self.w - self.r_margin, y)
        self.set_line_width(0.2)
        self.set_y(y + 4)
        self.set_text_color(23, 33, 43)
        if self.draft:
            with self.local_context(fill_opacity=0.08, text_color=(179, 38, 30)):
                self.set_font("DejaVu", "B", 80)
                with self.rotation(35, self.w / 2, self.h / 2):
                    self.text(self.w / 2 - 70, self.h / 2 + 10, "DRAFT")
            self.set_font("DejaVu", "", 9)

    def footer(self):
        self.set_y(-16)
        self.set_draw_color(*LINE)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.set_font("DejaVu", "", 7)
        self.set_text_color(*GREY)
        foot = (self.s.doc_footer or "").replace("\n", "  ·  ")
        self.cell(0, 5, foot[:180], new_x="LMARGIN", new_y="NEXT")
        self.cell(0, 4, f"{self.title_text} {self.number or ''}  ·  Page {self.page_no()} of {{nb}}", align="R")

    # -- building blocks
    def meta(self, rows: list[tuple[str, str]]):
        """Small label/value pairs under the title, on the right."""
        rows = [(k, v) for k, v in rows if v]
        if not rows:
            return
        y0 = self.get_y()
        x = self.w - self.r_margin - 80
        for k, v in rows:
            self.set_x(x)
            self.set_font("DejaVu", "", 8)
            self.set_text_color(*GREY)
            self.cell(32, 5, k)
            self.set_font("DejaVu", "B", 8.5)
            self.set_text_color(23, 33, 43)
            self.cell(48, 5, str(v), align="R", new_x="LMARGIN", new_y="NEXT")
        self.meta_bottom = self.get_y()
        self.set_y(y0)

    def parties(self, boxes: list[tuple[str, str]]):
        """Address boxes (Bill to, Ship to, Supplier...) on the left, beside the meta block."""
        y0 = self.get_y()
        width = (self.w - self.l_margin - self.r_margin - 86) / max(1, len(boxes))
        bottom = y0
        for i, (label, text) in enumerate(boxes):
            x = self.l_margin + i * (width + 3)
            self.set_xy(x, y0)
            self.set_font("DejaVu", "B", 7.5)
            self.set_text_color(*self.brand)
            self.cell(width, 4.5, label.upper(), new_x="LEFT", new_y="NEXT")
            self.set_font("DejaVu", "", 8.5)
            self.set_text_color(23, 33, 43)
            self.multi_cell(width, 4.2, text or "—", align="L", new_x="LEFT", new_y="NEXT")
            bottom = max(bottom, self.get_y())
        self.set_y(max(bottom, getattr(self, "meta_bottom", y0)) + 5)

    def table(self, cols: list[tuple[str, float, str]], rows: list[list[str]]):
        """cols: (title, width in mm, align L/R/C). Repeats the header row on new pages."""
        if self.get_y() < getattr(self, "meta_bottom", 0):
            self.set_y(self.meta_bottom + 5)
        total_w = sum(c[1] for c in cols)
        scale = (self.w - self.l_margin - self.r_margin) / total_w
        cols = [(t, w * scale, a) for t, w, a in cols]

        def head():
            self.set_font("DejaVu", "B", 7.5)
            self.set_fill_color(*self.brand)
            self.set_text_color(255, 255, 255)
            for t, w, a in cols:
                self.cell(w, 6.5, f" {t} " if a != "R" else f"{t} ", align=a, fill=True)
            self.ln()
            self.set_text_color(23, 33, 43)

        head()
        self.set_font("DejaVu", "", 8.2)
        self.set_draw_color(*LINE)
        for k, row in enumerate(rows):
            heights = []
            for (_t, w, _a), val in zip(cols, row, strict=True):
                lines = self.multi_cell(w - 2, 4.2, str(val), dry_run=True, output="LINES")
                heights.append(max(1, len(lines)) * 4.2 + 2.4)
            hgt = max(heights)
            if self.get_y() + hgt > self.page_break_trigger:
                self.add_page()
                head()
                self.set_font("DejaVu", "", 8.2)
            y = self.get_y()
            x = self.l_margin
            if k % 2:
                self.set_fill_color(247, 249, 250)
                self.rect(x, y, sum(c[1] for c in cols), hgt, style="F")
            for (_t, w, a), val in zip(cols, row, strict=True):
                self.set_xy(x + 1, y + 1.2)
                self.multi_cell(w - 2, 4.2, str(val), align=a)
                x += w
            self.set_y(y + hgt)
            self.line(self.l_margin, self.get_y(), self.l_margin + sum(c[1] for c in cols), self.get_y())
        self.ln(3)

    def totals(self, rows: list[tuple[str, str, bool]]):
        """Right-aligned totals; bold rows get a rule above."""
        x = self.w - self.r_margin - 80
        if self.get_y() + 7 * len(rows) > self.page_break_trigger:
            self.add_page()
        for label, value, strong in rows:
            self.set_x(x)
            if strong:
                self.set_draw_color(*self.brand)
                self.line(x, self.get_y(), x + 80, self.get_y())
                self.set_font("DejaVu", "B", 10)
            else:
                self.set_font("DejaVu", "", 8.5)
            self.cell(45, 6, label)
            self.cell(35, 6, value, align="R", new_x="LMARGIN", new_y="NEXT")
        self.ln(3)

    def block(self, label: str, text: str):
        if not (text or "").strip():
            return
        if self.get_y() + 14 > self.page_break_trigger:
            self.add_page()
        self.set_font("DejaVu", "B", 7.5)
        self.set_text_color(*self.brand)
        self.cell(0, 4.5, label.upper(), new_x="LMARGIN", new_y="NEXT")
        self.set_font("DejaVu", "", 8.5)
        self.set_text_color(23, 33, 43)
        self.multi_cell(0, 4.3, text, align="L", new_x="LMARGIN", new_y="NEXT")
        self.ln(2.5)

    def signatures(self, labels: list[str], intro: str = ""):
        if self.get_y() + 38 > self.page_break_trigger:
            self.add_page()
        self.ln(4)
        if intro:
            self.set_font("DejaVu", "", 8.5)
            self.multi_cell(0, 4.3, intro, align="L", new_x="LMARGIN", new_y="NEXT")
            self.ln(8)
        else:
            self.ln(10)
        width = (self.w - self.l_margin - self.r_margin - 6 * (len(labels) - 1)) / len(labels)
        y = self.get_y()
        for i, label in enumerate(labels):
            x = self.l_margin + i * (width + 6)
            self.set_draw_color(60, 60, 60)
            self.line(x, y, x + width, y)
            self.set_xy(x, y + 1)
            self.set_font("DejaVu", "", 7.5)
            self.set_text_color(*GREY)
            self.cell(width, 4, label)
        self.set_text_color(23, 33, 43)
        self.set_y(y + 10)

    def barcode(self, x: float, y: float, data: str, *, w: float, h: float, gs1: bool = False):
        mods = barcodes.widths(data, gs1=gs1)
        unit = w / sum(mods)
        self.set_fill_color(0, 0, 0)
        bar, cx = True, x
        for m in mods:
            if bar:
                self.rect(cx, y, m * unit, h, style="F")
            cx += m * unit
            bar = not bar

    def output_bytes(self) -> bytes:
        return bytes(self.output())


def local_dt(dt: datetime | None, tz: str = "UTC") -> datetime | None:
    if dt is None:
        return None
    try:
        return dt.astimezone(ZoneInfo(tz))
    except Exception:
        return dt
