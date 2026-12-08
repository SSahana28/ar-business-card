"""QR code, printable AR business card PNG, and vCard generators."""

from __future__ import annotations

import io
from typing import Any

import qrcode
from PIL import Image, ImageDraw, ImageFont

THEME_PALETTES = {
    "cyber-dark": {
        "bg": (15, 23, 42),
        "accent": (56, 189, 248),
        "accent2": (168, 85, 247),
        "text": (248, 250, 252),
        "muted": (148, 163, 184),
        "panel": (30, 41, 59),
    },
    "glass-emerald": {
        "bg": (6, 44, 38),
        "accent": (52, 211, 153),
        "accent2": (34, 211, 238),
        "text": (236, 253, 245),
        "muted": (167, 243, 208),
        "panel": (13, 74, 62),
    },
    "royal-gold": {
        "bg": (24, 20, 17),
        "accent": (251, 191, 36),
        "accent2": (245, 158, 11),
        "text": (255, 251, 235),
        "muted": (214, 211, 209),
        "panel": (41, 34, 28),
    },
    "minimal-light": {
        "bg": (248, 250, 252),
        "accent": (37, 99, 235),
        "accent2": (79, 70, 229),
        "text": (15, 23, 42),
        "muted": (71, 85, 105),
        "panel": (226, 232, 240),
    },
}


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Attempt to load a crisp system TTF font, falling back to Pillow default."""
    candidates = (
        ["arialbd.ttf", "seguisb.ttf", "DejaVuSans-Bold.ttf"]
        if bold
        else ["arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def generate_qr_image(data: str, box_size: int = 10, border: int = 2) -> Image.Image:
    """Generate a PIL Image containing a high-contrast QR code."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(data)
    qr.make(fit=True)
    return qr.make_image(fill_color="black", back_color="white").convert("RGB")


def generate_qr_bytes(data: str) -> bytes:
    """Return PNG bytes for a QR code encoding the given string."""
    img = generate_qr_image(data, box_size=12, border=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _draw_ar_fiducial(draw: ImageDraw.ImageDraw, x: int, y: int, size: int, color: tuple[int, int, int]) -> None:
    """Draw an L-shaped AR tracking corner fiducial."""
    t = 6
    draw.rectangle([x, y, x + size, y + t], fill=color)
    draw.rectangle([x, y, x + t, y + size], fill=color)


def generate_printable_card_bytes(card: dict[str, Any], target_url: str) -> bytes:
    """Render a 1050x600 printable AR business card PNG with QR and fiducial markers."""
    palette = THEME_PALETTES.get(card.get("template", "cyber-dark"), THEME_PALETTES["cyber-dark"])
    width, height = 1050, 600
    img = Image.new("RGB", (width, height), palette["bg"])
    draw = ImageDraw.Draw(img)

    # Subtle accent bar and right-hand QR panel
    draw.rectangle([0, 0, width, 12], fill=palette["accent"])
    draw.rectangle([0, height - 12, width, height], fill=palette["accent2"])
    draw.rounded_rectangle([670, 56, 995, 544], radius=24, fill=palette["panel"])

    # AR corner fiducial markers for reliable visual framing
    m = 28
    s = 44
    accent = palette["accent"]
    draw.rectangle([m, m, m + s, m + 6], fill=accent)
    draw.rectangle([m, m, m + 6, m + s], fill=accent)
    draw.rectangle([width - m - s, m, width - m, m + 6], fill=accent)
    draw.rectangle([width - m - 6, m, width - m, m + s], fill=accent)
    draw.rectangle([m, height - m - 6, m + s, height - m], fill=accent)
    draw.rectangle([m, height - m - s, m + 6, height - m], fill=accent)
    draw.rectangle([width - m - s, height - m - 6, width - m, height - m], fill=accent)
    draw.rectangle([width - m - 6, height - m - s, width - m, height - m], fill=accent)

    font_tag = _load_font(22, bold=True)
    font_name = _load_font(48, bold=True)
    font_role = _load_font(26, bold=False)
    font_info = _load_font(22, bold=False)
    font_small = _load_font(18, bold=True)

    # Card ID pill
    card_id = str(card.get("card_id", "AR100"))
    draw.rounded_rectangle([64, 68, 224, 112], radius=12, fill=palette["panel"], outline=accent, width=2)
    draw.text((86, 77), f"ID: {card_id}", font=font_tag, fill=accent)

    # Name, Designation, Company
    name = (card.get("name") or "Unnamed")[:28]
    designation = (card.get("designation") or "")[:40]
    company = (card.get("company") or "")[:40]

    draw.text((64, 145), name, font=font_name, fill=palette["text"])
    if designation:
        draw.text((64, 212), designation, font=font_role, fill=accent)
    if company:
        draw.text((64, 250), company, font=font_role, fill=palette["muted"])

    # Divider line
    draw.rectangle([64, 305, 620, 307], fill=palette["panel"])

    # Contact details (masked when card requires a security passcode)
    y_pos = 332
    if card.get("is_protected") and card.get("locked"):
        draw.text((64, y_pos), "SECURITY PASS PROTECTED", font=font_tag, fill=accent)
        draw.text(
            (64, y_pos + 40),
            "Scan QR or enter Card ID + Passcode to view contact details.",
            font=font_small,
            fill=palette["muted"],
        )
    else:
        details = [
            ("TEL", card.get("phone", "")),
            ("MAIL", card.get("email", "")),
            ("WEB", card.get("website", "")),
            ("LOC", card.get("location", "")),
        ]
        for label, value in details:
            if not value:
                continue
            draw.text((64, y_pos), f"{label}:", font=font_small, fill=accent)
            draw.text((135, y_pos - 2), str(value)[:42], font=font_info, fill=palette["text"])
            y_pos += 44

    # QR code inside right panel
    qr_img = generate_qr_image(target_url, box_size=9, border=2).resize((260, 260), Image.Resampling.NEAREST)
    draw.rounded_rectangle([702, 92, 964, 354], radius=16, fill=(255, 255, 255))
    img.paste(qr_img, (703, 93))

    draw.text((712, 382), "SCAN FOR LIVE AR", font=font_tag, fill=palette["text"])
    draw.text((718, 418), "3D Icons • Video • vCard", font=font_small, fill=palette["muted"])
    draw.rounded_rectangle([725, 464, 940, 506], radius=10, fill=accent)
    draw.text((754, 474), f"CARD {card_id}", font=font_tag, fill=(15, 23, 42))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def generate_vcard(card: dict[str, Any]) -> str:
    """Build a standard vCard 3.0 payload for saving directly to phone contacts."""
    def esc(val: str) -> str:
        return (val or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    lines = [
        "BEGIN:VCARD",
        "VERSION:3.0",
        f"FN:{esc(card.get('name', ''))}",
    ]
    if card.get("company"):
        lines.append(f"ORG:{esc(card['company'])}")
    if card.get("designation"):
        lines.append(f"TITLE:{esc(card['designation'])}")
    if card.get("phone"):
        lines.append(f"TEL;TYPE=CELL:{esc(card['phone'])}")
    if card.get("email"):
        lines.append(f"EMAIL;TYPE=INTERNET:{esc(card['email'])}")
    if card.get("website"):
        lines.append(f"URL:{esc(card['website'])}")
    if card.get("location"):
        lines.append(f"ADR;TYPE=WORK:;;{esc(card['location'])};;;;")
    if card.get("bio"):
        lines.append(f"NOTE:{esc(card['bio'])} (AR Card ID: {esc(card.get('card_id', ''))})")
    lines.append("END:VCARD")
    return "\r\n".join(lines) + "\r\n"
