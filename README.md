# Porcello Men's Watch Monitor

Adapted from `topper-scraper` to monitor [Porcello Jewelers Men's Watches](https://porcellos.com/watches/?type=Mens).

## How It Works
Unlike Topper Jewelers (which exposes a single Shopify `products.json` feed), Porcello Jewelers runs on WordPress (`inventory` custom post type) where all active Men's listings appear on `https://porcellos.com/watches/?type=Mens` and pricing/specs/post IDs live on each individual `/inventory/<slug>/` page.

- **`scraper.py`** fetches the Men's catalog landing page, concurrently scrapes each watch's detail page (`post_id`, title, inferred brand/vendor, price, optional compare-at/sale price, MSRP, SKU, specs, and image), stores history in SQLite (`porcello.db`), detects price drops (**Special**), sold watches, and removed listings, and sends Discord webhook embeds.
- **`app.py`** serves a dark glassmorphic Flask dashboard (default port `5003`) with **Active**, **Special**, **Sold**, and **Deleted** tabs.

## Setup
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env and add DISCORD_WEBHOOK_URL=...
```

## Usage
```bash
# Initial seed without flooding Discord:
python3 scraper.py --no-alerts

# Regular scheduled scrape (sends Discord alerts for new, price-dropped, and sold watches):
python3 scraper.py

# Run web dashboard (dev):
python3 app.py

# Run web dashboard (production):
gunicorn --bind 0.0.0.0:5003 --workers 2 app:app
```
