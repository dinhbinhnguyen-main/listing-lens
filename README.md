# Rental Screenshot Analyzer

Extract structured Vietnamese real estate rental listings from Facebook screenshots using **Google Gemini Free Tier** (`google-genai`), store them in **SQLite WAL**, and review them via **CLI** or **Streamlit Web UI**.

## 1. Environment Setup

```bash
conda activate listing-lens
cp .env.example .env
# Edit .env and set your GEMINI_API_KEY from Google AI Studio
```

## 2. Fast Multi-Image CLI

```bash
# Analyze multiple files and/or folders recursively
python cli.py analyze ~/Downloads/shot1.jpg ~/Desktop/dalat_screenshots/

# Dry-run without writing to SQLite or copying images
python cli.py analyze ~/Downloads/*.jpg --dry-run --json

# Check live Gemini models available on your API key
python cli.py models

# Search and stats
python cli.py stats
python cli.py search -k "Hoàng Diệu" --min-price 3 --max-price 10
```

## 3. Local Streamlit Web UI

```bash
streamlit run app.py
```

## 4. Run Unit Tests

```bash
python -m unittest discover -s tests -v
```
