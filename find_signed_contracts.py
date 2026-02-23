#!/usr/bin/env python3
"""find_signed_contracts.py

Detects whether PDF, DOCX, XLSX, and image documents have been signed.

Detection is based entirely on document CONTENT — not filenames.

Core strategy
─────────────
1.  Locate signature fields via text extraction / OCR (label-anchored: looks
    for "Signature:", "Name:", "Date:", etc.)
2.  Analyse what is IN that field using two complementary checks:
      a. TEXT analysis  – is the value after the label real content or blanks?
      b. COLOR DEVIATION – does the text/pixels in the value region differ
         in colour from the document's dominant/background colour?
         (No specific colour is hard-coded; any deviation is treated as ink.)
3.  Combine signals to produce a confidence level: high / medium / low / none.

File-type specifics
───────────────────
PDF
  • Dominant text colour computed from all text spans (weighted by char count).
  • Spans in the signature-field value position that deviate in colour from the
    dominant → "coloured signature ink".
  • Text fields (Name:/Date:) checked for real vs blank values.
  • Digital-signature widgets and ink annotations as bonus signals.

DOCX
  • Signature paragraph found by label matching.
  • Runs in that paragraph that deviate in colour from the document dominant
    colour and contain real text → signed.
  • Runs that are all underscores → blank field indicator.

Image (PNG / JPG / TIFF)
  • OCR (pytesseract) locates each "Signature / Name / Date" label word and
    returns its bounding box.
  • The VALUE REGION (area to the right of the label word) is cropped from the
    original image.
  • Background colour = per-image mode pixel (typically white).
  • Colour deviation = fraction of pixels in the value region that differ
    significantly from background.  Any non-trivial deviation means ink is
    present.
  • Text-field analysis on the full OCR string as a corroborating check.

XLSX
  • XML-DSig signatures in _xmlsignatures/.
  • Signed VML signature-line objects.
  • Non-dominant font colour via colour-deviation check on xl/styles.xml fonts vs dominant.
"""

from __future__ import annotations
import argparse
import csv
import math
import os
import re
import threading
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field, asdict
from typing import List, Optional, Tuple
from concurrent.futures import ProcessPoolExecutor
from functools import partial

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import fitz          # PyMuPDF  (pip install pymupdf)
from PIL import Image
import pytesseract   # pip install pytesseract  (+ Tesseract binary)

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

# ─────────────────────────────────────────────────────────────────────────────
# Global settings
# ─────────────────────────────────────────────────────────────────────────────

SUPPORTED_EXTS = {".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}

# Colour-distance threshold (Euclidean in 0-255 RGB space).
# Text whose colour distance from the dominant text colour exceeds this is
# considered "unusual" (potentially signature ink in a different colour).
COLOR_DIST_THRESHOLD = 40

# Pixel-deviation bounds for image value-region analysis.
# PIXEL_DEVIATION_MAX is used directly in _image_color_deviation_in_sig_area.
# PIXEL_DEVIATION_MIN is defined here for reference only; that function uses
# 0.05 (5 %) as a hardcoded lower bound to exclude faint template/border lines.
PIXEL_DEVIATION_MIN = 0.015   # 1.5 % — reference; effective lower bound is 0.05
PIXEL_DEVIATION_MAX = 0.70    # 70 % — cap out solid fills / dark backgrounds

# OOXML Word namespace
NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

# ── Text patterns ─────────────────────────────────────────────────────────────
SIG_LABEL_RE   = re.compile(r'^(?:authorized\s+)?signature\s*:\s*(.*)$', re.IGNORECASE)
NAME_LABEL_RE  = re.compile(r'^name\s*:\s*(.+)$',  re.IGNORECASE)
DATE_LABEL_RE  = re.compile(r'^date\s*:\s*(.+)$',  re.IGNORECASE)
TITLE_LABEL_RE = re.compile(r'^title\s*:\s*(.+)$', re.IGNORECASE)

# Any word that starts a signature field label (used in OCR bounding-box search)
FIELD_LABEL_START_RE = re.compile(
    r'^(signature|sign|name|date|title|authorized)$', re.IGNORECASE
)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _value_filled(text: str) -> bool:
    """True when *text* is real content — not blanks, underscores or dashes."""
    cleaned = text.strip().strip("_").strip("-").strip()
    return len(cleaned) > 2


def _promote(current: str, new: str) -> str:
    """Return the higher confidence label."""
    rank = {"none": 0, "low": 1, "medium": 2, "high": 3}
    return new if rank.get(new, 0) > rank.get(current, 0) else current


def _color_int_to_rgb(color_int: int) -> Tuple[int, int, int]:
    """Unpack a PyMuPDF packed-integer colour into (R, G, B) bytes."""
    return (color_int >> 16) & 0xFF, (color_int >> 8) & 0xFF, color_int & 0xFF


def _hex6_to_rgb(hex6: str) -> Optional[Tuple[int, int, int]]:
    """Convert a 6-char hex string to (R, G, B).  Returns None on error."""
    try:
        hex6 = hex6.lstrip("#").strip()
        return int(hex6[0:2], 16), int(hex6[2:4], 16), int(hex6[4:6], 16)
    except (ValueError, IndexError):
        return None


def _rgb_distance(a: Tuple[int, int, int], b: Tuple[int, int, int]) -> float:
    """Euclidean distance in RGB space (0–441 range)."""
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _dominant_color_int(spans: list[dict]) -> int:
    """
    Return the dominant text colour from a list of PyMuPDF span dicts.
    Weights each colour by the character count of spans using it so that
    rare decorative colours (e.g. white header text) don't dominate.
    """
    weight: Counter = Counter()
    for s in spans:
        weight[s.get("color", 0)] += len(s.get("text", ""))
    return weight.most_common(1)[0][0] if weight else 0


# ─────────────────────────────────────────────────────────────────────────────
# Result type
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Finding:
    path: str
    file_type: str
    signature_found: bool
    confidence: str                     # "high" | "medium" | "low" | "none"
    methods: List[str] = field(default_factory=list)
    evidence: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["methods"] = "; ".join(self.methods)
        return d


# ─────────────────────────────────────────────────────────────────────────────
# Shared text-field analysis (used by both PDF and image paths)
# ─────────────────────────────────────────────────────────────────────────────

def _analyse_text_fields(lines: list[str]) -> Tuple[str, list[str]]:
    """
    Locate the signature section then check whether its fields are filled.

    Strategy
    ────────
    1.  Scan for the "Signature:" label.  Record its line index and whether
        its value is filled (signed) or blank (unsigned).
    2.  Search for "Name:" and "Date:" only from the signature label onward.
        If no signature label is found, restrict to the last 25 % of lines so
        that document-header "Date:" fields (e.g. an invoice date at the top)
        are never mistaken for signature-section dates.
    3.  Filter out "Date:" values that contain extra content (e.g. "| Destination:")
        or exceed 35 chars — these are metadata lines, not signature dates.

    Returns ('signed' | 'unsigned' | 'unknown', [evidence strings]).
    """
    sig_label_idx: Optional[int] = None
    sig_blank = sig_filled = False
    evidence: list[str] = []

    # Pass 1: find the signature label and its value
    for i, raw in enumerate(lines):
        s = raw.strip()
        m = SIG_LABEL_RE.match(s)
        if m:
            val = m.group(1)
            if _value_filled(val):
                sig_filled = True
                sig_label_idx = i
                evidence.append(f"Signature field value: {val.strip()!r}")
            else:
                sig_blank = True
                sig_label_idx = i
            break   # stop at first signature label

    # Pass 2: look for Name: / Date: only in the signature section
    if sig_label_idx is not None:
        search_from = sig_label_idx
    else:
        # No explicit "Signature:" label — look in the last 25 % of lines
        search_from = max(0, int(len(lines) * 0.75))

    name_filled = date_filled = False

    for raw in lines[search_from:]:
        s = raw.strip()

        nm = NAME_LABEL_RE.match(s)
        if nm and _value_filled(nm.group(1)):
            name_filled = True
            evidence.append(f"Name field value: {nm.group(1).strip()!r}")

        dm = DATE_LABEL_RE.match(s)
        if dm:
            date_val = dm.group(1).strip()
            # Reject metadata/header dates: those contain "|" or extra text
            if _value_filled(date_val) and "|" not in date_val and len(date_val) <= 35:
                date_filled = True
                evidence.append(f"Date field value: {date_val!r}")

    if sig_filled or (name_filled and date_filled) or name_filled or date_filled:
        return "signed", evidence
    if sig_blank:
        return "unsigned", ["Signature field is blank (underscore placeholder)"]
    return "unknown", []


# ─────────────────────────────────────────────────────────────────────────────
# PDF detection
# ─────────────────────────────────────────────────────────────────────────────

def _pdf_collect_spans(page: fitz.Page) -> list[dict]:
    """Return every non-empty text span on *page* as a flat list of dicts."""
    spans = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if span.get("text", "").strip():
                    spans.append(span)
    return spans


def _pdf_color_deviation(doc: fitz.Document) -> Tuple[str, list[str]]:
    """
    Detect whether any text in the document deviates in colour from the
    dominant text colour AND carries real content (not underscores/blanks).

    This is intentionally colour-agnostic — it catches blue ink, red stamps,
    green annotations, etc. without knowing in advance what colour signatures use.

    Returns ('signed' | 'unsigned' | 'unknown', [evidence]).
    """
    evidence: list[str] = []

    for page_num, page in enumerate(doc, 1):
        all_spans = _pdf_collect_spans(page)
        if len(all_spans) < 3:
            continue

        dominant_int = _dominant_color_int(all_spans)
        dominant_rgb = _color_int_to_rgb(dominant_int)

        for s in all_spans:
            c = s.get("color", 0)
            if c == dominant_int:
                continue

            rgb = _color_int_to_rgb(c)

            # Skip near-white text (header/footer on dark backgrounds)
            if all(ch > 200 for ch in rgb):
                continue

            dist = _rgb_distance(rgb, dominant_rgb)
            if dist < COLOR_DIST_THRESHOLD:
                continue  # Similar enough to dominant — not a significant deviation

            txt = s.get("text", "").strip()
            if _value_filled(txt):
                dom_hex = "#%02x%02x%02x" % dominant_rgb
                ink_hex = "#%02x%02x%02x" % rgb
                evidence.append(
                    f"Page {page_num}: text {txt!r} rendered in {ink_hex} "
                    f"(document dominant colour is {dom_hex}, distance {dist:.0f})"
                )
                return "signed", evidence

    return "unknown", []


def _pdf_text_fields(doc: fitz.Document) -> Tuple[str, list[str]]:
    """Extract full text and run label:value analysis."""
    all_lines = []
    for page in doc:
        all_lines.extend(page.get_text().splitlines())
    return _analyse_text_fields(all_lines)


def _pdf_digital_sigs(doc: fitz.Document) -> list[str]:
    evidence = []
    try:
        sf = doc.get_sigflags()
        if sf in (1, 3):
            evidence.append(f"AcroForm SigFlags={sf} — digital signature present")
    except AttributeError:
        pass
    for page_num, page in enumerate(doc, 1):
        for widget in page.widgets() or []:
            if widget.field_type == 6 and widget.is_signed:
                evidence.append(
                    f"Signed digital-signature field {widget.field_name!r} on page {page_num}"
                )
    return evidence


def _pdf_ink_annotations(doc: fitz.Document) -> list[str]:
    evidence = []
    for page_num, page in enumerate(doc, 1):
        for annot in page.annots() or []:
            if annot.type[0] == 15:   # PDF_ANNOT_INK
                evidence.append(f"Hand-drawn ink annotation on page {page_num}")
    return evidence


def detect_pdf(path: str, enable_ocr: bool) -> Finding:
    methods:    list[str] = []
    evidence:   list[str] = []
    confidence: str       = "none"

    try:
        doc = fitz.open(path)
    except Exception as exc:
        return Finding(path, ".pdf", False, "none", [], f"Cannot open: {exc}")

    with doc:
        # 1. Hard proof: digital signature widgets / ink annotations
        dig = _pdf_digital_sigs(doc)
        if dig:
            methods.append("digital-signature")
            evidence.extend(dig)
            confidence = _promote(confidence, "high")

        ink = _pdf_ink_annotations(doc)
        if ink:
            methods.append("ink-annotation")
            evidence.extend(ink)
            confidence = _promote(confidence, "high")

        # 2. Colour deviation — any text in a non-dominant colour that carries
        #    real content signals that someone filled in the signature field.
        cd_status, cd_ev = _pdf_color_deviation(doc)
        if cd_status == "signed":
            methods.append("color-deviation")
            evidence.extend(cd_ev)
            confidence = _promote(confidence, "high")

        # 3. Text field analysis — reads Name:/Date: labels for real values.
        tf_status, tf_ev = _pdf_text_fields(doc)
        if tf_status == "signed" and confidence == "none":
            methods.append("filled-text-fields")
            evidence.extend(tf_ev)
            confidence = _promote(confidence, "medium")
        elif tf_status == "unsigned" and confidence == "none":
            methods.append("blank-text-fields")
            evidence.extend(tf_ev)

        # 4. OCR fallback for fully scanned / image-only PDFs
        if enable_ocr and confidence == "none":
            ocr_lines: list[str] = []
            for page in doc:
                mat = fitz.Matrix(2, 2)
                pix = page.get_pixmap(matrix=mat, alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                ocr_lines.extend(pytesseract.image_to_string(img).splitlines())
            ocr_status, ocr_ev = _analyse_text_fields(ocr_lines)
            if ocr_status == "signed":
                methods.append("ocr-filled-fields")
                evidence.extend(ocr_ev)
                confidence = _promote(confidence, "low")

    return Finding(
        path, ".pdf",
        signature_found=confidence != "none",
        confidence=confidence,
        methods=methods,
        evidence="; ".join(evidence),
    )


# ─────────────────────────────────────────────────────────────────────────────
# DOCX detection
# ─────────────────────────────────────────────────────────────────────────────

def _docx_color_deviation(zip_path: str) -> Tuple[str, list[str]]:
    """
    Analyse every text run's colour relative to the document dominant colour.

    Algorithm:
    1.  Walk all runs, collect (text, colour_hex) pairs.
    2.  Compute the dominant colour (most characters in that colour, weighted).
    3.  For runs in or near a "Signature:" paragraph:
          – If run colour deviates AND text is real content → signed.
          – If run colour deviates AND text is all underscores → unsigned blank field.
    4.  Return verdict.

    "Auto" / missing colour is treated as (0, 0, 0) — i.e. it contributes to
    the dominant black baseline and is never a deviation.
    """
    evidence: list[str] = []
    try:
        with zipfile.ZipFile(zip_path) as z:
            if "word/document.xml" not in z.namelist():
                return "unknown", []
            with z.open("word/document.xml") as f:
                root = ET.fromstring(f.read())
    except Exception as exc:
        return "unknown", [f"XML parse error: {exc}"]

    # Collect all (text, hex_color) for every run
    all_runs: list[Tuple[str, str]] = []   # (text, hex6 or "000000")
    for run in root.findall(f".//{{{NS_W}}}r"):
        txt = "".join(t.text or "" for t in run.findall(f".//{{{NS_W}}}t"))
        if not txt.strip():
            continue
        rpr = run.find(f"{{{NS_W}}}rPr")
        color_hex = "000000"
        if rpr is not None:
            cel = rpr.find(f"{{{NS_W}}}color")
            if cel is not None:
                val = (cel.get(f"{{{NS_W}}}val") or "").lower().lstrip("#")
                if val and val != "auto":
                    color_hex = val
        all_runs.append((txt, color_hex))

    if not all_runs:
        return "unknown", []

    # Dominant colour (weighted by character count, same as PDF path)
    weight: Counter = Counter()
    for txt, hex6 in all_runs:
        weight[hex6] += len(txt)
    dominant_hex = weight.most_common(1)[0][0]
    dominant_rgb = _hex6_to_rgb(dominant_hex) or (0, 0, 0)

    # Find the paragraph(s) that contain the signature label, then check
    # what colour the value text (after ":") uses.
    body = root.find(f"{{{NS_W}}}body")
    if body is None:
        return "unknown", []

    for para in body.findall(f".//{{{NS_W}}}p"):
        para_text = "".join(t.text or "" for t in para.findall(f".//{{{NS_W}}}t"))
        if not SIG_LABEL_RE.match(para_text.strip()):
            continue

        # This paragraph contains a "Signature: …" label.
        # Inspect each run's colour vs. the dominant.
        for run in para.findall(f"{{{NS_W}}}r"):
            run_txt = "".join(t.text or "" for t in run.findall(f".//{{{NS_W}}}t"))
            if not run_txt.strip():
                continue

            rpr = run.find(f"{{{NS_W}}}rPr")
            color_hex = "000000"
            if rpr is not None:
                cel = rpr.find(f"{{{NS_W}}}color")
                if cel is not None:
                    val = (cel.get(f"{{{NS_W}}}val") or "").lower().lstrip("#")
                    if val and val != "auto":
                        color_hex = val.zfill(6)

            run_rgb = _hex6_to_rgb(color_hex) or (0, 0, 0)
            dist = _rgb_distance(run_rgb, dominant_rgb)

            if dist >= COLOR_DIST_THRESHOLD:
                if _value_filled(run_txt):
                    evidence.append(
                        f"Signature field value {run_txt.strip()!r} rendered in "
                        f"#{color_hex} (dominant #{dominant_hex}, distance {dist:.0f})"
                    )
                    return "signed", evidence
                elif set(run_txt.strip()) <= {"_", " "}:
                    evidence.append(
                        f"Signature field has blank underscore placeholder "
                        f"in #{color_hex} (dominant #{dominant_hex})"
                    )
                    return "unsigned", evidence

    return "unknown", []


def _docx_text_fields(zip_path: str) -> Tuple[str, list[str]]:
    """Fallback: extract paragraph text and run label:value analysis."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            if "word/document.xml" not in z.namelist():
                return "unknown", []
            with z.open("word/document.xml") as f:
                root = ET.fromstring(f.read())
    except Exception:
        return "unknown", []

    body = root.find(f"{{{NS_W}}}body")
    if body is None:
        return "unknown", []

    lines = []
    for para in body.findall(f".//{{{NS_W}}}p"):
        txt = "".join(t.text or "" for t in para.findall(f".//{{{NS_W}}}t"))
        if txt.strip():
            lines.append(txt)
    return _analyse_text_fields(lines)


def _ooxml_digital_sigs(zip_path: str) -> list[str]:
    """Check for XML-DSig digital signatures in _xmlsignatures/."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            sig_files = [
                n for n in z.namelist()
                if n.lower().startswith("_xmlsignatures/") and n.lower().endswith(".xml")
            ]
            if sig_files:
                return [f"Digital XML signature(s): {', '.join(sig_files)}"]
    except Exception:
        pass
    return []


def detect_docx(path: str, enable_ocr: bool) -> Finding:
    methods:    list[str] = []
    evidence:   list[str] = []
    confidence: str       = "none"

    # 1. Digital signatures
    dig = _ooxml_digital_sigs(path)
    if dig:
        methods.append("digital-signature")
        evidence.extend(dig)
        confidence = _promote(confidence, "high")

    # 2. Colour deviation in signature paragraphs
    cd_status, cd_ev = _docx_color_deviation(path)
    if cd_status == "signed":
        methods.append("color-deviation")
        evidence.extend(cd_ev)
        confidence = _promote(confidence, "high")
    elif cd_status == "unsigned" and confidence == "none":
        methods.append("blank-placeholder")
        evidence.extend(cd_ev)

    # 3. Text field fallback
    if confidence == "none":
        tf_status, tf_ev = _docx_text_fields(path)
        if tf_status == "signed":
            methods.append("filled-text-fields")
            evidence.extend(tf_ev)
            confidence = _promote(confidence, "medium")

    return Finding(
        path, ".docx",
        signature_found=confidence != "none",
        confidence=confidence,
        methods=methods,
        evidence="; ".join(evidence),
    )


# ─────────────────────────────────────────────────────────────────────────────
# XLSX detection
# ─────────────────────────────────────────────────────────────────────────────

def detect_xlsx(path: str, enable_ocr: bool) -> Finding:
    methods:    list[str] = []
    evidence:   list[str] = []
    confidence: str       = "none"

    # 1. Digital signatures
    dig = _ooxml_digital_sigs(path)
    if dig:
        methods.append("digital-signature")
        evidence.extend(dig)
        confidence = _promote(confidence, "high")

    # 2. VML signed signature lines
    try:
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if not name.lower().endswith(".vml"):
                    continue
                with z.open(name) as f:
                    content = f.read().decode("utf-8", errors="ignore")
                m = re.search(r'issigned\s*=\s*["\']([^"\']+)["\']', content, re.IGNORECASE)
                if m and m.group(1).lower() in ("t", "true", "1"):
                    evidence.append(f"Signed VML signature line in {name}")
                    methods.append("signature-line")
                    confidence = _promote(confidence, "high")
    except Exception:
        pass

    # 3. Colour-deviation check on xl/styles.xml
    # Compare each font's colour to the dominant font colour.
    try:
        with zipfile.ZipFile(path) as z:
            if "xl/styles.xml" in z.namelist():
                with z.open("xl/styles.xml") as f:
                    styles = ET.fromstring(f.read())

                SS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
                fonts_el = styles.find(f"{{{SS}}}fonts")
                font_colors: list[Tuple[int, int, int]] = []
                if fonts_el is not None:
                    for font in fonts_el:
                        for cel in font.findall(f"{{{SS}}}color"):
                            rgb_str = (cel.get("rgb") or "")[-6:]
                            rgb = _hex6_to_rgb(rgb_str)
                            if rgb:
                                font_colors.append(rgb)

                if len(font_colors) > 1:
                    # Dominant font colour
                    dom_rgb = Counter(font_colors).most_common(1)[0][0]
                    deviating = [
                        fc for fc in font_colors
                        if _rgb_distance(fc, dom_rgb) >= COLOR_DIST_THRESHOLD
                        and not all(ch > 200 for ch in fc)   # skip near-white
                    ]
                    if deviating:
                        sample_hex = "#%02x%02x%02x" % deviating[0]
                        dom_hex    = "#%02x%02x%02x" % dom_rgb
                        evidence.append(
                            f"Font colour deviation detected: {sample_hex} vs "
                            f"dominant {dom_hex}"
                        )
                        methods.append("color-deviation")
                        confidence = _promote(confidence, "medium")
    except Exception:
        pass

    return Finding(
        path, ".xlsx",
        signature_found=confidence != "none",
        confidence=confidence,
        methods=methods,
        evidence="; ".join(evidence),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Image detection
# ─────────────────────────────────────────────────────────────────────────────

def _image_color_deviation_in_sig_area(img: Image.Image) -> list[str]:
    """
    Pixel-level colour deviation anchored to OCR bounding boxes.

    Unlike a naive full-image scan this is restricted to:
      • Only label words that include a colon immediately after them in the OCR
        stream (i.e. "Name:" not standalone "Signature" or "Date of Birth").
      • Only labels appearing in the BOTTOM 40 % of the image, where
        signature fields are almost always placed.
      • A higher deviation threshold than body-text labels to exclude
        template borders, decorative lines, and blank form lines.

    Uses numpy. Skipped gracefully if numpy is not installed.
    """
    if not HAS_NUMPY:
        return []

    try:
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    except Exception:
        return []

    arr       = np.array(img.convert("RGB"), dtype=np.float32)
    h_img, w_img = arr.shape[:2]
    sig_zone_y  = int(h_img * 0.60)      # bottom 40 % of image

    # Estimate background as median pixel (works for white / near-white forms)
    small  = img.resize((max(1, img.width // 8), max(1, img.height // 8))).convert("RGB")
    flat   = np.array(small).reshape(-1, 3)
    bg_rgb = np.median(flat, axis=0)

    words  = data["text"]
    evidence: list[str] = []
    seen_y_bands: set[int] = set()

    for idx in range(len(words)):
        word = (words[idx] or "").strip()
        if not FIELD_LABEL_START_RE.match(word):
            continue

        y0 = data["top"][idx]
        if y0 < sig_zone_y:
            continue          # skip labels outside the bottom 40 %

        # Require the next OCR token to be ":" or the word itself to end with ":"
        # (so we only process "Name:" / "Date:" labels, not standalone "Signature")
        next_word = (words[idx + 1] if idx + 1 < len(words) else "").strip()
        if not (word.endswith(":") or next_word == ":"):
            continue

        y_band = y0 // 30
        if y_band in seen_y_bands:
            continue
        seen_y_bands.add(y_band)

        x0 = data["left"][idx]
        x1 = x0 + data["width"][idx]
        y1 = y0 + data["height"][idx]

        # VALUE REGION: immediately to the right, same height band
        rv_x0 = min(x1 + 5,  w_img)
        rv_y0 = max(y0 - 3,  0)
        rv_x1 = min(x1 + 320, w_img)
        rv_y1 = min(y1 + 5,   h_img)

        if rv_x1 <= rv_x0 or rv_y1 <= rv_y0:
            continue

        region   = arr[rv_y0:rv_y1, rv_x0:rv_x1]
        dist_map = np.sqrt(np.sum((region - bg_rgb) ** 2, axis=2))
        deviant  = float(np.mean(dist_map > COLOR_DIST_THRESHOLD))

        # 5 % lower bound to exclude template lines / decorative borders
        if 0.05 < deviant < PIXEL_DEVIATION_MAX:
            hex_bg = "#%02x%02x%02x" % tuple(int(x) for x in bg_rgb)
            evidence.append(
                f"Ink in value region of '{word}' label "
                f"({deviant:.1%} pixel deviation from background {hex_bg})"
            )

    return evidence


def detect_image(path: str, enable_ocr: bool) -> Finding:
    """
    Signature detection for standalone image files.

    Primary method  : OCR full-text → label:value field analysis.
                      Checked in the signature section only (bottom of document).
    Secondary method: Pixel colour deviation in the value region of Name:/Date:
                      labels in the bottom 40 % of the image.

    These two signals are independent and complementary: one catches filled
    text fields, the other catches any non-background ink even when OCR fails.
    """
    ext = os.path.splitext(path)[1].lower()

    if not enable_ocr:
        return Finding(
            path, ext, False, "none", [],
            "OCR disabled — pass --ocr flag (or enable in GUI) for image detection",
        )

    try:
        img = Image.open(path).convert("RGB")
    except Exception as exc:
        return Finding(path, ext, False, "none", [], f"Cannot open image: {exc}")

    methods:    list[str] = []
    evidence:   list[str] = []
    confidence: str       = "none"

    # 1. Full OCR text → label:value analysis (primary)
    try:
        ocr_text = pytesseract.image_to_string(img)
    except Exception as exc:
        ocr_text = ""
        evidence.append(f"OCR error: {exc}")

    tf_status, tf_ev = _analyse_text_fields(ocr_text.splitlines())
    if tf_status == "signed":
        methods.append("ocr-filled-fields")
        evidence.extend(tf_ev)
        confidence = _promote(confidence, "medium")
    elif tf_status == "unsigned" and confidence == "none":
        methods.append("ocr-blank-fields")
        evidence.extend(tf_ev)

    # 2. Pixel colour deviation in value regions (secondary, bottom-40%-only)
    pix_ev = _image_color_deviation_in_sig_area(img)
    if pix_ev:
        methods.append("pixel-color-deviation")
        evidence.extend(pix_ev)
        confidence = _promote(
            confidence,
            "high" if tf_status == "signed" else "medium",
        )

    return Finding(
        path, ext,
        signature_found=confidence != "none",
        confidence=confidence,
        methods=methods,
        evidence="; ".join(evidence),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Dispatcher
# ─────────────────────────────────────────────────────────────────────────────

def detect_signature(path: str, enable_ocr: bool = False) -> Finding:
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".pdf":
            return detect_pdf(path, enable_ocr)
        elif ext == ".docx":
            return detect_docx(path, enable_ocr)
        elif ext == ".xlsx":
            return detect_xlsx(path, enable_ocr)
        elif ext in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
            return detect_image(path, enable_ocr)
        else:
            return Finding(path, ext, False, "none", [], "Unsupported file type")
    except Exception as exc:
        return Finding(path, ext, False, "none", [], f"Unhandled error: {exc}")


# ─────────────────────────────────────────────────────────────────────────────
# Scan runner
# ─────────────────────────────────────────────────────────────────────────────

def run_scan(
    input_path: str,
    out_csv:    str,
    recursive:  bool,
    enable_ocr: bool,
) -> List[Finding]:
    filepaths: list[str] = []
    if os.path.isfile(input_path):
        filepaths.append(input_path)
    else:
        for dirpath, _, filenames in os.walk(input_path):
            for fname in filenames:
                if os.path.splitext(fname)[1].lower() in SUPPORTED_EXTS:
                    filepaths.append(os.path.join(dirpath, fname))
            if not recursive:
                break

    _detect  = partial(detect_signature, enable_ocr=enable_ocr)
    findings: List[Finding] = []

    with ProcessPoolExecutor() as executor:
        for result in executor.map(_detect, filepaths):
            findings.append(result)

    if findings:
        fieldnames = ["path", "file_type", "signature_found",
                      "confidence", "methods", "evidence"]
        with open(out_csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows([fi.to_dict() for fi in findings])

    return findings


# ─────────────────────────────────────────────────────────────────────────────
# GUI
# ─────────────────────────────────────────────────────────────────────────────

class SignatureTriageGUI:
    def __init__(self, master: tk.Tk):
        self.master = master
        master.title("Signature Triage Tool")

        self.input_path = tk.StringVar()
        self.output_csv = tk.StringVar(value="signature_report.csv")
        self.recursive  = tk.BooleanVar(value=True)
        self.enable_ocr = tk.BooleanVar(value=False)

        tk.Label(master, text="Input File/Folder:").grid(row=0, column=0, sticky="w", padx=5, pady=5)
        tk.Entry(master, textvariable=self.input_path, width=58).grid(row=0, column=1, padx=5)
        tk.Button(master, text="Browse", command=self._browse_input).grid(row=0, column=2, padx=5)

        tk.Label(master, text="Output CSV:").grid(row=1, column=0, sticky="w", padx=5, pady=5)
        tk.Entry(master, textvariable=self.output_csv, width=58).grid(row=1, column=1, padx=5)
        tk.Button(master, text="Browse", command=self._browse_output).grid(row=1, column=2, padx=5)

        tk.Checkbutton(master, text="Recursive scan",
                       variable=self.recursive).grid(row=2, column=0, sticky="w", padx=5, pady=3)
        tk.Checkbutton(master, text="Enable OCR (required for image files)",
                       variable=self.enable_ocr).grid(row=2, column=1, sticky="w", padx=5)

        tk.Button(master, text="Start Scan",
                  command=self._start_scan).grid(row=3, column=1, pady=10)

        self.status = tk.Label(master, text="Ready", bd=1, relief="sunken", anchor="w")
        self.status.grid(row=4, column=0, columnspan=3, sticky="ew", padx=5, pady=2)

        frame = ttk.Frame(master)
        frame.grid(row=5, column=0, columnspan=3, sticky="nsew", padx=5, pady=5)
        master.grid_rowconfigure(5, weight=1)
        master.grid_columnconfigure(1, weight=1)

        cols = ("File", "Type", "Signed", "Confidence", "Methods", "Evidence")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings")
        for col, w in zip(cols, (220, 55, 55, 80, 160, 380)):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=w)
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        sb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("signed",   background="#d4edda")
        self.tree.tag_configure("unsigned", background="#f8d7da")

    def _browse_input(self):
        p = filedialog.askdirectory()
        if p:
            self.input_path.set(p)

    def _browse_output(self):
        p = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV files", "*.csv")]
        )
        if p:
            self.output_csv.set(p)

    def _start_scan(self):
        if not self.input_path.get():
            messagebox.showwarning("Input Error", "Please specify an input folder.")
            return
        self.status.config(text="Scanning…")
        self.tree.delete(*self.tree.get_children())
        threading.Thread(
            target=self._run,
            args=(self.input_path.get(), self.output_csv.get(),
                  self.recursive.get(), self.enable_ocr.get()),
            daemon=True,
        ).start()

    def _run(self, input_val, output_val, recursive_val, enable_ocr_val):
        try:
            if enable_ocr_val:
                try:
                    pytesseract.get_tesseract_version()
                except pytesseract.TesseractNotFoundError:
                    messagebox.showwarning("OCR Warning", "Tesseract not found — OCR disabled.")
                    enable_ocr_val = False

            findings = run_scan(input_val, output_val, recursive_val, enable_ocr_val)
            self.master.after(0, self._show_results, findings)
            signed = sum(1 for f in findings if f.signature_found)
            self.master.after(
                0, self.status.config,
                {"text": f"Done — {len(findings)} scanned, {signed} signed."},
            )
            messagebox.showinfo("Done", f"Results saved to:\n{output_val}")
        except Exception as exc:
            self.master.after(0, self.status.config, {"text": f"Error: {exc}"})
            messagebox.showerror("Scan Error", str(exc))

    def _show_results(self, findings: List[Finding]):
        for f in findings:
            tag = "signed" if f.signature_found else "unsigned"
            self.tree.insert("", "end", tags=(tag,), values=(
                os.path.basename(f.path),
                f.file_type,
                "YES" if f.signature_found else "no",
                f.confidence,
                "; ".join(f.methods),
                f.evidence,
            ))


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────

def main():
    import sys

    ap = argparse.ArgumentParser(
        description="Detect signatures in PDF, DOCX, XLSX, and image files."
    )
    ap.add_argument("--input",        help="Input file or folder.")
    ap.add_argument("--out",          default="signature_report.csv", help="Output CSV.")
    ap.add_argument("--no-recursive", action="store_true")
    ap.add_argument("--gui",          action="store_true")
    ap.add_argument("--ocr",          action="store_true",
                    help="Enable OCR (required for image files; needs Tesseract).")
    args = ap.parse_args()

    if len(sys.argv) == 1:
        args.gui = True

    if args.gui:
        root = tk.Tk()
        SignatureTriageGUI(root)
        root.mainloop()
    elif args.input:
        if args.ocr:
            try:
                pytesseract.get_tesseract_version()
            except pytesseract.TesseractNotFoundError:
                print("Warning: Tesseract not found — OCR disabled.")
                args.ocr = False
        findings = run_scan(args.input, args.out, not args.no_recursive, args.ocr)
        signed = sum(1 for f in findings if f.signature_found)
        print(f"\nScanned {len(findings)} file(s) — {signed} signed, "
              f"{len(findings) - signed} unsigned.\n")
        for f in sorted(findings, key=lambda x: x.path):
            flag   = "SIGNED  " if f.signature_found else "unsigned"
            conf   = f.confidence.upper()[:4]
            fname  = os.path.basename(f.path)
            print(f"  [{flag}] [{conf}] {fname}")
            if f.evidence:
                # Print each semicolon-delimited evidence item on its own indented line
                for ev in f.evidence.split("; "):
                    print(f"           {ev}")
        print(f"\nResults written to: {args.out}")
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
