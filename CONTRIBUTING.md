# Contributing to Signature Triage Tool

Thank you for your interest in contributing to the Signature Triage Tool!

## Getting Started

1. Fork the repository.
2. Clone your fork:
   ```bash
   git clone https://github.com/<your-username>/signature-triage-tool.git
   cd signature-triage-tool
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Create a feature branch:
   ```bash
   git checkout -b feature/your-feature-name
   ```

## Development Guidelines

### Code Style

- Follow [PEP 8](https://peps.python.org/pep-0008/) conventions.
- Use type hints for function signatures.
- Include docstrings for all public functions and classes.
- Keep functions focused and modular.

### Adding New Signature Detection Logic

The core detection logic resides in `find_signed_contracts.py`.

1. **Understand existing logic:** Familiarise yourself with `detect_signature` (the
   dispatcher) and the `detect_pdf`, `detect_docx`, `detect_xlsx`, and `detect_image`
   functions. The shared helpers `_analyse_text_fields`, `_dominant_color_int`, and
   `_rgb_distance` are used across multiple file-type paths.

2. **New file format support:**
   - Create a `detect_<format>(path, enable_ocr)` function following the existing pattern.
   - Register it in `detect_signature()` based on file extension.
   - Add any required external libraries to `requirements.txt`.
   - Update `README.md` and `ARCHITECTURE.md` to document the new format.

3. **Improving colour deviation:**
   - Adjust `COLOR_DIST_THRESHOLD` (default 40) — lower for higher sensitivity, raise
     to reduce false positives in decoratively coloured documents.
   - The dominant colour is computed in `_dominant_color_int` (PDF/image) or via a
     `Counter` over `w:color` run attributes (DOCX). Both weight by character count.

4. **Improving text field analysis:**
   - Extend `SIG_LABEL_RE`, `NAME_LABEL_RE`, or `DATE_LABEL_RE` to match non-English
     or custom field names.
   - The anchoring logic in `_analyse_text_fields` (signature section only) must be
     preserved to avoid false positives from document-header dates.

### Extending Output Formats

- Modify `run_scan` to write JSON, Excel, or other formats in addition to the current
  CSV output.

## Pull Request Process

1. Ensure your code follows the development guidelines above.
2. Update `README.md`, `ARCHITECTURE.md`, and `CONTRIBUTING.md` if your changes
   introduce new features, modify existing behaviour, or affect the architectural overview.
3. Test thoroughly with sample files: signed, unsigned, each supported file type,
   with and without `--ocr`.
4. Provide a clear and concise Pull Request description explaining what changed and why.
5. Link any related issues.

## Reporting Issues

When reporting a bug, please include:

- Python version (`python --version`)
- Operating system
- Error message and full traceback
- File type that triggered the issue (do **not** include sensitive file content)
- Steps to reproduce

## Security

If you discover a security vulnerability, please report it responsibly by contacting
the maintainers directly. Do **not** open a public issue.

## License

By contributing, you agree that your contributions will be licensed under the
[MIT License](LICENSE).
