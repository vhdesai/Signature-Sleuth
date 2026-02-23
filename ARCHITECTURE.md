# Signature Triage Tool — Architecture

Version: 2.0.0

## Overview

The Signature Triage Tool detects whether PDF, Word OOXML (DOCX), Excel OOXML (XLSX), and
image files have been signed. Detection is based entirely on document **content** — filenames
are never used as a signal.

The tool provides both a CLI for batch processing and a Tkinter GUI for interactive use.
Files are processed in parallel via `ProcessPoolExecutor` and results are written to a CSV report.

---

## Core Detection Principles

### Why the old keyword approach failed

Every unsigned contract template contains the word "Signature:" — so matching that word flags
every file as signed. The v2 rewrite abandons keyword presence entirely in favour of two
complementary signals:

1. **Colour deviation** — does the text or pixels in the signature field use a *different colour*
   from the rest of the document? In this corpus, signatures are consistently rendered in a
   distinct colour (e.g. blue ink) while blank placeholder underscores use a different,
   desaturated colour (grey) or the same black as the body.

2. **Field-value analysis** — after locating the "Signature:" label, are the "Name:" and
   "Date:" fields that follow it filled with real content, or left blank/underscored?

No specific colour value is hard-coded. The dominant colour is computed dynamically from each
document, and any span whose colour deviates by more than a configurable threshold is flagged.

---

## Data Model

```python
@dataclass
class Finding:
    path:             str        # absolute path to the scanned file
    file_type:        str        # ".pdf", ".docx", ".xlsx", ".png", etc.
    signature_found:  bool       # True if any method produced confidence != "none"
    confidence:       str        # "high" | "medium" | "low" | "none"
    methods:          list[str]  # detection methods that fired
    evidence:         str        # human-readable explanation
```

`confidence` is promoted upward as successive methods fire — it is never lowered.

---

## Detection Strategies by File Type

### PDF (`detect_pdf`)

Strategies are applied in priority order; later steps are skipped once HIGH confidence
is reached (unless `--ocr` is also requested).

| Priority | Method | Confidence |
|---|---|---|
| 1 | **Digital signature widgets** — `page.widgets()` filtered to `field_type == 6`; `widget.is_signed` checked | HIGH |
| 2 | **Ink annotations** — `page.annots()` filtered to annotation type 15 (`PDF_ANNOT_INK`) | HIGH |
| 3 | **Colour deviation** — dominant text colour computed from all spans (weighted by character count); any span with Euclidean RGB distance > threshold AND real text content → signed | HIGH |
| 4 | **Text field analysis** — full text extracted, "Signature:" label located, then "Name:" and "Date:" checked *only in lines after the label* (prevents invoice header dates from triggering false positives) | MEDIUM |
| 5 | **OCR fallback** — pages rendered at 2× scale with PyMuPDF, then passed to pytesseract; result fed to text field analysis. Only runs when `--ocr` is set and confidence is still "none" | LOW |

**Dominant colour calculation** (`_dominant_color_int`): each colour value is weighted by
the total character count of all spans using it. This ensures that rare decorative colours
(e.g. white text in a table header on a black background) do not override the dominant
black body text.

### DOCX (`detect_docx`)

| Priority | Method | Confidence |
|---|---|---|
| 1 | **Digital XML signatures** — checks for `_xmlsignatures/*.xml` inside the OOXML ZIP container (W3C XML-DSig standard, per ECMA-376) | HIGH |
| 2 | **Colour deviation in signature paragraph** — finds the paragraph matching `SIG_LABEL_RE`, then checks each run's `w:color val` against the document dominant colour. A deviating run with real text → signed (HIGH); a deviating run of all underscores → unsigned indicator | HIGH |
| 3 | **Text field fallback** — same anchored field-value analysis as the PDF path | MEDIUM |

### XLSX (`detect_xlsx`)

| Priority | Method | Confidence |
|---|---|---|
| 1 | **Digital XML signatures** — same `_xmlsignatures/` check as DOCX | HIGH |
| 2 | **Signed VML signature lines** — inspects `xl/drawings/*.vml` for `<o:signatureline issigned="t">` | HIGH |
| 3 | **Font colour deviation** — parses `xl/styles.xml` fonts, computes dominant font colour, flags deviating non-white fonts | MEDIUM |

### Image files — PNG, JPG, TIFF (`detect_image`)

Requires `--ocr` flag (Tesseract must be installed).

| Priority | Method | Confidence |
|---|---|---|
| 1 | **OCR text field analysis** — pytesseract extracts text; "Signature:" label located; "Name:" and "Date:" checked only after the label or in the last 25 % of lines. Date values containing `\|` or exceeding 35 chars are excluded (they are document metadata, not signature dates) | MEDIUM |
| 2 | **Pixel colour deviation** — uses `pytesseract.image_to_data` to locate label words (only in bottom 40 % of image, only words immediately followed by `:`); value region (320 px to the right) sampled; fraction of pixels deviating from background median > 5 % → ink present. Requires `numpy`. | MEDIUM → HIGH (if both signals fire) |

---

## Text Field Analysis — Anchoring Logic

`_analyse_text_fields(lines)` avoids false positives from document-header "Date:" fields
(e.g. an invoice date at the top of the page) by following this algorithm:

1. Scan all lines to find the first "Signature:" label. Record its line index.
2. If found, look for "Name:" and "Date:" labels **only from that index onward**.
3. If no "Signature:" label is present (the label was replaced by the actual name in some
   formats), look only in the **last 25 % of lines**.
4. Reject any "Date:" value that contains `|` or is longer than 35 characters.

---

## Orchestration (`run_scan`)

```
run_scan(input_path, out_csv, recursive, enable_ocr)
    │
    ├── Walk directory tree → list[str] of file paths
    │
    ├── ProcessPoolExecutor.map(detect_signature, filepaths)
    │       Each worker process calls the appropriate detect_* function
    │       based on file extension.
    │
    └── Write CSV report (path, file_type, signature_found,
                          confidence, methods, evidence)
```

---

## User Interfaces

### CLI

```
python find_signed_contracts.py --input <path> [--out report.csv]
                                [--ocr] [--no-recursive] [--gui]
```

When no arguments are supplied the script launches the GUI automatically.

### GUI (`SignatureTriageGUI`)

Built with `tkinter` / `ttk`. The scan runs in a daemon `threading.Thread` to keep the UI
responsive. Results are posted back to the main thread via `master.after()`. Rows are
colour-coded green (signed) / red (unsigned).

---

## Dependencies

| Package | Purpose | Required |
|---|---|---|
| `pymupdf` | PDF text/span extraction, page rendering, widget and annotation inspection | Yes |
| `pillow` | Image loading and conversion | Yes |
| `pytesseract` | OCR for images and scanned PDFs | Yes (for OCR features) |
| `numpy` | Pixel-level colour deviation in image value regions | Optional |

Standard library: `zipfile`, `xml.etree.ElementTree`, `csv`, `re`, `math`,
`collections.Counter`, `concurrent.futures`, `tkinter`.

Note: `pypdf` and `python-docx` are **not** used. OOXML files are parsed directly as
ZIP archives with stdlib `xml.etree.ElementTree`, eliminating two dependencies.

---

## Extension Points

1. **New file formats** — add a `detect_<format>` function and register it in `detect_signature()`.
2. **Stronger colour detection** — lower `COLOR_DIST_THRESHOLD` (default 40) for higher
   sensitivity, or raise it to reduce false positives in documents with decorative colouring.
3. **Additional field labels** — extend `SIG_LABEL_RE`, `NAME_LABEL_RE`, `DATE_LABEL_RE`
   to match non-English or custom field names.
4. **Additional output formats** — extend `run_scan` to write JSON or Excel in addition to CSV.
5. **ML-based detection** — replace or supplement the colour deviation check with a
   handwriting classifier for greater robustness on documents that do not use colour coding.

---

## Security Notes

- All processing is local. No data is transmitted to external services.
- Tesseract OCR runs as a subprocess on the local machine.
- No API keys, credentials, or external network calls are used.
- User-supplied file paths are passed directly to `fitz.open()` and `zipfile.ZipFile()`;
  contributors should be aware of path-traversal risks if inputs are untrusted.
