# Security Policy

## Reporting a Vulnerability

We take the security of the Signature Triage Tool seriously. If you discover a security
vulnerability, please report it **privately** by contacting the project maintainers
directly (see the repository contact information or open a GitHub Security Advisory).

**Please do NOT open a public issue.** Publicly disclosing vulnerabilities can put users
at risk before a fix is available.

### When Reporting, Please Include

- A clear and concise description of the vulnerability.
- Steps to reproduce it.
- The affected version(s) of the Signature Triage Tool.
- Any potential impact.
- A proof-of-concept, if available.

We will acknowledge your report promptly and work to address the vulnerability as quickly
as possible. We will keep you informed of progress toward a fix.

## Security Considerations for This Tool

All document processing is **local**. No file content, metadata, or results are
transmitted to external services. The specific constraints are:

- **Tesseract OCR** runs as a local subprocess via `pytesseract`; no network calls.
- **No API keys or credentials** are required or used.
- **File paths** supplied by the user are passed directly to `fitz.open()` and
  `zipfile.ZipFile()`. Callers integrating this tool into a larger system should
  validate and sanitise paths to prevent directory-traversal issues when inputs
  originate from untrusted sources.
- **OOXML ZIP parsing** uses stdlib `xml.etree.ElementTree`, which is not vulnerable
  to XML External Entity (XXE) attacks in its default configuration; no external DTDs
  or entity resolvers are enabled.

## Security Best Practices for Contributors

- **Input validation:** Validate file paths and types at system boundaries.
- **Dependency hygiene:** Keep dependencies up-to-date; check for known CVEs in
  `pymupdf`, `pillow`, `pytesseract`, and `numpy`.
- **Least privilege:** Run the tool with the minimum filesystem permissions needed.
- **Error handling:** Avoid leaking sensitive file content through error messages or
  stack traces exposed to end users.
- **No hardcoded secrets:** This tool requires no credentials; do not add any.

Thank you for helping keep the Signature Triage Tool secure.
