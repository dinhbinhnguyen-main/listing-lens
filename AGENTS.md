# Screenshot Analyze - Project Rules

## 1. Conda Environment Mandate (STRICT)
- **Conda Environment Name**: `listing-lens`
- **Python Binary Path**: `/Volumes/KINGSTON/miniconda3/envs/listing-lens/bin/python`
- **Pip Binary Path**: `/Volumes/KINGSTON/miniconda3/envs/listing-lens/bin/pip`
- **ALL** Python commands, CLI runs, Streamlit launches, and unit tests MUST run inside `listing-lens`.

## 2. Language & Domain Standards
- All user-facing UI elements (labels, buttons, headers, filters, status badges, error messages) MUST be strictly in English.
- All code identifiers, comments, docstrings, and logs MUST be in English.
- Extracted real estate field values (`poster_name`, `group_name`, `address_raw`, `price_text`, `specs_summary`, `phone_raw`) preserve original Vietnamese text from screenshots.

## 3. Architecture & AI Model Policy
- Use the official `google-genai` SDK (`from google import genai`).
- Default free-tier model priority: `gemini-3.8-flash` -> `gemini-3.5-flash-lite` -> `gemini-3.6-flash` -> `gemini-flash-latest` -> `gemini-flash-lite-latest`.
- SQLite operates in WAL mode (`data/listings.db`) with deduplication by SHA-256 `file_hash`.
