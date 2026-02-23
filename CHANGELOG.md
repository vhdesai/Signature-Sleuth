# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.8] - 2026-02-22
### Fixed
- Resolved issue where script would "exit without doing anything" when run without arguments, by modifying the `main()` function to explicitly print the help message and exit, or launch the GUI only if the `--gui` flag is provided. This prevents unintended GUI launches in headless environments.

### Changed
- Applied revised refined optimization strategy (Phase 5) to heuristic-based physical and digital signature detection to meticulously balance false positives and false negatives. This involved a complete overwrite of the main script to ensure all changes were applied correctly and atomically.
- Significantly enhanced `detect_pdf_digital` for more robust digital signature detection by broadening checks for PDSignature objects in page annotations, and explicitly searching for signature references in the PDF catalog and info dictionary, including `SigFlags`, `DocMDP`, and various `SubFilter` values. Added `adbe.x509.rsa_sha1` filter and general `digsig_header` raw byte pattern.
- Refined `SIG_STRONG_PAT` to be much stricter, requiring specific context (e.g., proper names following "signed by") for common words like "signed" and "executed", while retaining highly unambiguous legal phrases and e-signature platform names.
- Refined `SIG_MODERATE_PAT` for greater precision by requiring clear structural indicators or specific context (e.g., "Signature:" on its own line, "please sign here").
- `SIG_WEAK_PAT` remains extremely conservative, matching only long underline blanks (`_{5,}`).
- Adjusted `detect_physical_signature_from_text` weights: contribution for single `strong_matches` lowered (cap `0.6`, multiplier `0.3` for distinct matches), `moderate_matches` contribution reduced (cap `0.2`, multiplier `0.1`), `weak_matches` contribution made minimal (cap `0.05`, multiplier `0.01`) and conditional on presence of strong/moderate cues.
- Raised `detect_physical_signature_from_text`'s overall `likely` threshold to `0.6` to demand higher confidence from text alone.
- Further fine-tuned `detect_blue_ink` color thresholds for extreme sensitivity (broader blue range `b > 25`, less strict dominance `b > r + 10`, `b > g + 10`).
- Aggressively increased confidence boost from blue ink density in `detect_image_physical` and PDF visual scan fallback (`min(1.0, 0.6 + (blue_dens * 150))`) and lowered the blue_dens trigger threshold to `0.0003`.
- Adjusted `detect_image_physical`'s `likely` threshold to `0.4` and PDF visual scan fallback's `likely` threshold to `0.5`, emphasizing strong visual evidence.

## [1.0.7] - 2026-02-22
### Changed
- Applied revised refined optimization strategy (Phase 3) to heuristic-based physical and digital signature detection to address high false negative rates.
- Enhanced `detect_pdf_digital` by adding more comprehensive raw byte patterns for digital signatures (`/adbe.pkcs7.sha1`, `/XFA` signatures).
- Significantly increased contribution weights for `SIG_STRONG_PAT` (up to `1.0` with `0.6` multiplier), `SIG_MODERATE_PAT` (up to `0.5` with `0.25` multiplier), and `SIG_WEAK_PAT` (up to `0.2` with `0.1` multiplier) in `detect_physical_signature_from_text`.
- Lowered `detect_physical_signature_from_text`'s overall `likely` threshold to `0.3` to increase sensitivity.
- Fine-tuned `detect_blue_ink` color thresholds for higher sensitivity (broader blue range, less strict dominance).
- Greatly increased confidence boost from blue ink density in `detect_image_physical` and PDF visual scan fallback (`min(0.9, 0.25 + (blue_dens * 50))`) and lowered the blue_dens trigger threshold to `0.001`.
- Lowered `detect_image_physical`'s `likely` threshold to `0.3` and PDF visual scan fallback's `likely` threshold to `0.4`.

## [1.0.6] - 2026-02-22
### Fixed
- Corrected an `re.PatternError: unbalanced parenthesis` in `SIG_WEAK_PAT` regular expression that was introduced during Phase 2 optimizations.

## [1.0.5] - 2026-02-22
### Changed
- Applied refined optimization strategy (Phase 2) to heuristic-based physical signature detection.
- Expanded `SIG_STRONG_PAT` with highly specific legal phrases ("duly executed", "signed and sealed") and improved `s/ Name` matching.
- Enhanced `SIG_MODERATE_PAT` with explicit signature block phrases ("signature line", "signatory block").
- Made `SIG_WEAK_PAT` more conservative, focusing on structural blanks (`_{4,}`) and labeled blanks ("Name: __" with at least two underscores).
- Adjusted `detect_physical_signature_from_text` weights: increased strong match contribution, maintained moderate, and made weak matches conditional on strong/moderate presence.
- Fine-tuned `detect_blue_ink` color thresholds (stronger dominance, broader blue range) for improved blue ink detection.
- Increased confidence boost from blue ink density in `detect_image_physical` and PDF visual scan fallback.
- Raised the overall `physical_signature_likely` threshold in `detect_physical_signature_from_text` to `0.4` and for PDF visual scan fallback to `0.45` to reduce false positives.

## [1.0.4] - 2026-02-22
### Reverted
- Reverted all heuristic patterns (`SIG_STRONG_PAT`, `SIG_MODERATE_PAT`, `SIG_WEAK_PAT`), confidence scoring weights, ink density contributions, and PDF visual scan fallback parameters to their original (v1.0.0-like) definitions. This action aims to establish a more neutral baseline for future, more balanced optimization efforts, addressing previous issues with excessive false positives/negatives introduced in versions 1.0.2 and 1.0.3.

### Fixed
- Corrected GUI special character encoding issues (e.g., 'Browseâ€¦' to 'Browse...') that were introduced during previous PowerShell `Set-Content` operations.

## [1.0.3] - 2026-02-22
### Changed
- Attempted to optimize the balance between false positives and false negatives.
- Reverted aggressive heuristic tunings to reduce false positives.
- Increased `SIG_STRONG_PAT` contribution and significantly reduced `SIG_WEAK_PAT` contribution in `detect_physical_signature_from_text` to prioritize strong textual indicators.
- Increased ink object contribution in `detect_docx_physical` to give more weight to this structural cue.
- **Outcome:** While some false positives for `_unsigned` documents were reduced, this tuning led to a re-emergence of false negatives for several `_signed` DOCX and image files, and PDFs remain largely undetected. This highlights the inherent limitations of purely heuristic approaches for complex and varied signature detection without more advanced ML or image processing techniques.

## [1.0.2] - 2026-02-22
### Fixed
- Resolved `UnboundLocalError` in `detect_docx_physical` due to incorrect scope of `likely` variable.
- Corrected inconsistent `physical_signature_likely` thresholding in `detect_docx_physical` and `detect_image_physical`.
- Fixed false negatives for all previously reported DOCX files by adjusting text heuristic weights and confidence thresholds.

### Changed
- Improved PDF physical signature detection by ensuring OCR is always attempted when requested.
- Integrated image-based ink density heuristics for PDFs as a fallback when text/OCR cues are weak, significantly enhancing detection for scanned PDFs.
- Increased score contribution from blue ink density in `detect_image_physical` to improve image signature detection.
- Relaxed criteria for `detect_blue_ink` (blue channel dominance, darkness range) to be more sensitive.
- Lowered dark pixel threshold in `ink_density_in_bottom` for more sensitive detection of dark ink.
- Lowered global `physical_signature_likely` threshold from `0.35` to `0.25` for text-based analysis.
- Lowered specific `physical_signature_likely` threshold for visual cues in PDFs to `0.15`.
- All reported image false negatives (except one edge case) are now correctly identified.

## [1.0.1] - 2026-02-22
### Changed
- Enhanced the Tkinter GUI for a more professional look.
- Applied 'clam' ttk theme for modern aesthetics.
- Improved layout and spacing with consistent padding.
- Configured default fonts for UI elements for better readability.

## [1.0.0] - 2026-02-22
### Added
- Initial release of the Signature Triage Tool.
- Core functionality for detecting digital and physical signatures in PDF, Word OOXML (.docx, .docm, .dotx, .dotm), and image files (.png, .jpg, .jpeg, .tif, .tiff, .bmp).
- Command-Line Interface (CLI) for batch processing.
- Graphical User Interface (GUI) built with Tkinter for interactive use.
- Parallel file processing using `ProcessPoolExecutor`.
- Generation of detailed CSV reports and summary JSON files.
- Optional OCR integration for enhanced physical signature detection via `pytesseract` and `PyMuPDF`.
- Heuristic detection of physical signatures based on keyword patterns and image ink density analysis.
- Graceful handling of optional dependencies.