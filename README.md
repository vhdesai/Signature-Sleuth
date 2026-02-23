# Signature Triage Tool v2.0.0

`find_signed_contracts.py` detects whether PDF, DOCX, XLSX, and image files have been
signed. Detection is based entirely on document **content** — filenames are never used
as a signal.

## How It Works

The tool uses two complementary detection strategies across all file types:

1. **Colour deviation** — the dominant text or pixel colour is computed dynamically for
   each document. Any text or pixel in the signature-field area that deviates from that
   dominant colour by more than a configurable threshold is treated as signature ink.
   No specific colour value is hard-coded.

2. **Field-value analysis** — after locating the "Signature:" label, the tool checks
   whether the "Name:" and "Date:" fields that follow it contain real content (signed)
   or blank underscores (unsigned). The search is anchored to the signature section to
   prevent false positives from document-header dates (e.g. invoice dates).

Signals combine into a confidence level: **high / medium / low / none**.

## Features

- **PDF:** Digital signature widgets, ink annotations, colour deviation, text field
  analysis, OCR fallback for scanned/image-only pages
- **DOCX:** XML-DSig digital signatures, colour deviation in signature paragraphs,
  text field analysis
- **XLSX:** XML-DSig digital signatures, signed VML signature lines, font colour deviation
- **Images (PNG, JPG, TIFF):** OCR text field analysis + pixel colour deviation in value
  regions (bottom 40 % of image); requires `--ocr` flag and `numpy`
- **Parallel processing:** `ProcessPoolExecutor` for efficient batch scanning
- **CSV report:** One row per file — path, type, signed status, confidence, methods,
  evidence
- **GUI + CLI:** Tkinter GUI for interactive use; CLI for scripting and automation

## Supported File Types

`.pdf`, `.docx`, `.xlsx`, `.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`

## Installation

### Prerequisites

- Python 3.10+
- For OCR features: [Tesseract-OCR](https://tesseract-ocr.github.io/tessdoc/Installation.html)
  installed on your system

### Python Dependencies

```bash
pip install -r requirements.txt
```

| Package | Required | Purpose |
|---|---|---|
| `pymupdf` | Yes | PDF text/span extraction, page rendering, widget and annotation inspection |
| `pillow` | Yes | Image loading and conversion |
| `pytesseract` | Yes (for OCR) | OCR for image files and scanned PDFs |
| `numpy` | Optional | Pixel-level colour deviation in image value regions |

> **Note:** `pypdf` and `python-docx` are **not** used. OOXML files (DOCX, XLSX) are
> parsed directly as ZIP archives using stdlib `xml.etree.ElementTree`, eliminating
> those dependencies.

## Usage

### Command-Line Interface

```bash
python find_signed_contracts.py --input <file_or_folder> [OPTIONS]
```

| Argument | Description |
|---|---|
| `--input <path>` | File or folder to scan (required for CLI mode) |
| `--out <file.csv>` | Output CSV path (default: `signature_report.csv`) |
| `--ocr` | Enable OCR — required for image files, optional for scanned PDFs |
| `--no-recursive` | Scan only the top-level directory, not subdirectories |
| `--gui` | Force-launch the GUI |

Running the script with **no arguments** launches the GUI automatically.

**Examples:**

```bash
# Scan a folder recursively with OCR enabled
python find_signed_contracts.py --input ./contracts --out report.csv --ocr

# Scan a single file
python find_signed_contracts.py --input ./contract.pdf
```

### Graphical User Interface

```bash
python find_signed_contracts.py
```

The GUI lets you browse for an input folder, set the output CSV path, toggle recursive
scanning and OCR, then view colour-coded results (green = signed, red = unsigned) in a
scrollable results table.

## Output

Results are written to a CSV file with these columns:

| Column | Description |
|---|---|
| `path` | Absolute path to the scanned file |
| `file_type` | File extension |
| `signature_found` | `True` if any method produced confidence ≠ "none" |
| `confidence` | `high` / `medium` / `low` / `none` |
| `methods` | Semicolon-separated list of detection methods that fired |
| `evidence` | Human-readable explanation of each signal |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT License — see [LICENSE](LICENSE).
