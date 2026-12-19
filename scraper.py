#!/usr/bin/env python3
"""
Porcello Jewelers Men's Watches Scraper.

Scrapes https://porcellos.com/watches/?type=Mens and each watch's detail page,
tracks inventory/price history in SQLite (porcello.db), and sends Discord alerts
for new watches, price drops (specials), and sold watches.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import os
import pathlib
import re
import sqlite3
import threading
import time
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

__version__ = "0.0.1"

# Configuration
HERE = pathlib.Path(__file__).parent
DEFAULT_DB_PATH = HERE / "porcello.db"
ENV_PATH = HERE / ".env"
BASE_URL = "https://porcellos.com"
LISTING_URL = "https://porcellos.com/watches/?type=Mens"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
REQUEST_TIMEOUT = 30
MAX_WORKERS = 5

# Canonical watch brands (pattern -> normalized brand name), matched longest-first.
BRAND_PATTERNS = [
    ("A. Lange & Söhne", "A. Lange & Söhne"),
    ("A. Lange & Sohne", "A. Lange & Söhne"),
    ("Audemars Piguet", "Audemars Piguet"),
    ("Baume & Mercier", "Baume & Mercier"),
    ("Bell & Ross", "Bell & Ross"),
    ("Carl F. Bucherer", "Carl F. Bucherer"),
    ("F.P. Journe", "F.P. Journe"),
    ("Franck Muller", "Franck Muller"),
    ("Frederique Constant", "Frederique Constant"),
    ("Federique Constant", "Frederique Constant"),  # Common Porcello spelling
    ("Girard-Perregaux", "Girard-Perregaux"),
    ("Girard Perregaux", "Girard-Perregaux"),
    ("Glashütte Original", "Glashütte Original"),
    ("Glashutte Original", "Glashütte Original"),
    ("Grand Seiko", "Grand Seiko"),
    ("Jaeger-LeCoultre", "Jaeger-LeCoultre"),
    ("Jaeger LeCoultre", "Jaeger-LeCoultre"),
    ("Maurice Lacroix", "Maurice Lacroix"),
    ("Patek Philippe", "Patek Philippe"),
    ("Raymond Weil", "Raymond Weil"),
    ("Richard Mille", "Richard Mille"),
    ("Roger Dubuis", "Roger Dubuis"),
    ("TAG Heuer", "TAG Heuer"),
    ("Ulysse Nardin", "Ulysse Nardin"),
    ("Vacheron Constantin", "Vacheron Constantin"),
    ("Van Cleef & Arpels", "Van Cleef & Arpels"),
    ("Blancpain", "Blancpain"),
    ("Breguet", "Breguet"),
    ("Breitling", "Breitling"),
    ("Bremont", "Bremont"),
    ("Bulgari", "Bulgari"),
    ("Bvlgari", "Bulgari"),
    ("Bulova", "Bulova"),
    ("Cartier", "Cartier"),
    ("Chopard", "Chopard"),
    ("Chronoswiss", "Chronoswiss"),
    ("Citizen", "Citizen"),
    ("Corum", "Corum"),
    ("Doxa", "Doxa"),
    ("Ebel", "Ebel"),
    ("Hamilton", "Hamilton"),
    ("Hermès", "Hermès"),
    ("Hermes", "Hermès"),
    ("Hublot", "Hublot"),
    ("IWC", "IWC"),
    ("Longines", "Longines"),
    ("Mido", "Mido"),
    ("Montblanc", "Montblanc"),
    ("Movado", "Movado"),
    ("Nomos", "Nomos"),
    ("Omega", "Omega"),
    ("Oris", "Oris"),
    ("Panerai", "Panerai"),
    ("Parmigiani", "Parmigiani"),
    ("Piaget", "Piaget"),
    ("Rado", "Rado"),
    ("Rolex", "Rolex"),
    ("Seiko", "Seiko"),
    ("Sinn", "Sinn"),
    ("Tissot", "Tissot"),
    ("Tudor", "Tudor"),
    ("Zenith", "Zenith"),
]
BRAND_REGEXES = [
    (re.compile(r"(?<![A-Za-z0-9])" + re.escape(pat) + r"(?![A-Za-z0-9])", re.IGNORECASE), canonical)
    for pat, canonical in sorted(BRAND_PATTERNS, key=lambda x: len(x[0]), reverse=True)
]

PRICE_RE = re.compile(r"\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)")
MSRP_RE = re.compile(r"MSRP\s*:\s*\$\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.IGNORECASE)
POSTID_RE = re.compile(r"\bpostid-(\d+)\b")
SKU_RE = re.compile(r"\(#\s*([^)]*?)\s*\)")

_thread_local = threading.local()


def load_env():
    if ENV_PATH.exists():
        with open(ENV_PATH) as f:
            for line in f:
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.strip().split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())


def get_session() -> requests.Session:
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        retry = Retry(
            total=3,
            backoff_factor=0.6,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET",),
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        _thread_local.session = session
    return session


def init_db(db_path: pathlib.Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS listings (
            id INTEGER PRIMARY KEY,
            title TEXT,
            vendor TEXT,
            price REAL,
            compare_at_price REAL,
            msrp REAL,
            sku TEXT,
            specs TEXT,
            url TEXT,
            image_url TEXT,
            status TEXT,
            first_seen TEXT,
            status_updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            listing_id INTEGER,
            price REAL,
            compare_at_price REAL,
            timestamp TEXT,
            FOREIGN KEY(listing_id) REFERENCES listings(id)
        );
        """
    )
    for col_def in (
        "compare_at_price REAL",
        "msrp REAL",
        "sku TEXT",
        "specs TEXT",
    ):
        try:
            conn.execute(f"ALTER TABLE listings ADD COLUMN {col_def}")
        except sqlite3.OperationalError:
            pass
    conn.commit()
    return conn


def extract_vendor(title: str) -> str:
    if not title:
        return "Unknown"
    for regex, canonical in BRAND_REGEXES:
        if regex.search(title):
            return canonical
    # Fallback: skip leading 4-digit year or qualifiers like "Rare", "Unpolished", "Vintage"
    cleaned = re.sub(
        r"^(?:(?:19|20)\d{2}\s+|(?:rare|unpolished|vintage|serial|pre-?owned|new|nos)\s+)+",
        "",
        title.strip(),
        flags=re.IGNORECASE,
    )
    first_word = cleaned.split()[0] if cleaned.split() else "Unknown"
    return first_word


def clean_sku(raw_text: str):
    if not raw_text:
        return None
    m = SKU_RE.search(raw_text)
    val = m.group(1).strip() if m else raw_text.strip().strip("()#").strip()
    return val or None


def parse_dollar_amount(text: str):
    m = PRICE_RE.search(text or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def parse_price_block(h3_elem):
    """
    Parse Porcello's `.inventory-item-info h3` element.
    Returns (price, compare_at_price, is_sold_text).
    """
    if h3_elem is None:
        return None, None, False

    full_text = " ".join(h3_elem.get_text(" ", strip=True).split())
    is_sold = bool(re.search(r"\bsold\b", full_text, re.IGNORECASE))

    # Check for explicit struck-through / compare-at prices (<del> or <s>)
    del_prices = []
    for tag in h3_elem.find_all(["del", "s", "strike"]):
        val = parse_dollar_amount(tag.get_text(" ", strip=True))
        if val is not None:
            del_prices.append(val)

    all_prices = [float(m.replace(",", "")) for m in PRICE_RE.findall(full_text)]
    if not all_prices:
        return None, None, is_sold

    if del_prices and len(all_prices) >= 2:
        compare_at = max(del_prices)
        remaining = [p for p in all_prices if p != compare_at]
        price = min(remaining) if remaining else min(all_prices)
        if compare_at > price:
            return price, compare_at, is_sold
        return price, None, is_sold

    if len(all_prices) >= 2:
        high, low = max(all_prices), min(all_prices)
        if high > low:
            return low, high, is_sold
        return low, None, is_sold

    return all_prices[0], None, is_sold


def stable_url_id(url: str) -> int:
    """Deterministic positive integer ID fallback if WordPress post ID is absent."""
    digest = hashlib.sha256(url.rstrip("/").encode("utf-8")).hexdigest()
    return int(digest[:14], 16)


def extract_post_id(soup: BeautifulSoup, url: str) -> int:
    shortlink = soup.find("link", rel="shortlink")
    if shortlink and shortlink.get("href"):
        qs = parse_qs(urlparse(shortlink["href"]).query)
        if "p" in qs and qs["p"] and qs["p"][0].isdigit():
            return int(qs["p"][0])

    if soup.body and soup.body.get("class"):
        classes = " ".join(soup.body.get("class", []))
        m = POSTID_RE.search(classes)
        if m:
            return int(m.group(1))

    return stable_url_id(url)


def parse_landing_page(html: str, base_url: str = BASE_URL) -> list:
    soup = BeautifulSoup(html, "html.parser")
    items = []
    seen_urls = set()

    for card in soup.select(".inventory-landing-item"):
        link = card.find("a", href=True)
        if not link:
            continue
        url = urljoin(base_url, link["href"].strip())
        if url in seen_urls:
            continue
        seen_urls.add(url)

        h4 = card.find("h4")
        title = " ".join(h4.get_text(" ", strip=True).split()) if h4 else ""
        img = card.find("img", src=True)
        image_url = urljoin(base_url, img["src"].strip()) if img else ""
        span = card.find("span")
        sku = clean_sku(span.get_text(" ", strip=True)) if span else None

        items.append(
            {
                "url": url,
                "title": title,
                "image_url": image_url,
                "sku": sku,
            }
        )

    return items


def parse_detail_page(html: str, url: str, fallback: dict = None) -> dict:
    fallback = fallback or {}
    soup = BeautifulSoup(html, "html.parser")

    post_id = extract_post_id(soup, url)
    info = soup.select_one(".inventory-item-info")

    h1 = info.find("h1") if info else soup.find("h1")
    title = " ".join(h1.get_text(" ", strip=True).split()) if h1 else fallback.get("title", "")

    h3 = info.find("h3") if info else None
    price, compare_at_price, sold_in_h3 = parse_price_block(h3)

    h5 = info.find("h5") if info else None
    sku = clean_sku(h5.get_text(" ", strip=True)) if h5 else None
    if not sku:
        sku = fallback.get("sku")

    p_elem = info.find("p") if info else None
    specs_lines = []
    if p_elem:
        for line in p_elem.get_text("\n").splitlines():
            cleaned = " ".join(line.split())
            if cleaned:
                specs_lines.append(cleaned)
    specs = "\n".join(specs_lines)

    msrp = None
    msrp_match = MSRP_RE.search(specs)
    if msrp_match:
        try:
            msrp = float(msrp_match.group(1).replace(",", ""))
        except ValueError:
            msrp = None

    # First product photo on detail page, falling back to landing thumbnail
    photo_img = soup.select_one(".inventory-item-photo .product-image img[src]")
    image_url = urljoin(BASE_URL, photo_img["src"].strip()) if photo_img else fallback.get("image_url", "")

    # Detect explicit "SOLD" badge/marker
    sold_in_title = bool(re.search(r"(?:^|\b|\[|\()sold(?:\b|\]|\)|$)", title, re.IGNORECASE))
    sold_in_class = bool(soup.select_one(".sold, .status-sold, .sold-badge"))
    status = "sold" if (sold_in_h3 or sold_in_title or sold_in_class) else "active"

    return {
        "id": post_id,
        "title": title,
        "vendor": extract_vendor(title),
        "price": price,
        "compare_at_price": compare_at_price,
        "msrp": msrp,
        "sku": sku,
        "specs": specs,
        "url": url,
        "image_url": image_url,
        "status": status,
    }


def fetch_detail_item(landing_item: dict):
    url = landing_item["url"]
    try:
        r = get_session().get(url, timeout=REQUEST_TIMEOUT)
        r.raise_for_status()
        return parse_detail_page(r.text, url, fallback=landing_item), None
    except Exception as exc:
        return None, f"{url}: {exc}"


def check_missing_item_status(url: str) -> str:
    """
    When an active watch disappears from /watches/?type=Mens, probe its detail
    URL once to distinguish an explicit 'sold' page from a deleted/404 page.
    """
    try:
        r = get_session().get(url, timeout=REQUEST_TIMEOUT, allow_redirects=True)
        if r.status_code in (404, 410):
            return "deleted"
        if r.status_code >= 400:
            return "deleted"
        if "/inventory/" not in urlparse(r.url).path:
            return "deleted"
        parsed = parse_detail_page(r.text, r.url)
        if parsed["status"] == "sold":
            return "sold"
        return "deleted"
    except Exception:
        return "deleted"


def format_price(val) -> str:
    if val is None:
        return "Call for Price"
    return f"${val:,.2f}"


def send_discord_alert(embed: dict, webhook_url: str, no_alerts: bool = False):
    if no_alerts:
        return
    if not webhook_url:
        print("No DISCORD_WEBHOOK_URL set. Skipping alert.")
        return

    payload = {"embeds": [embed]}
    try:
        r = requests.post(webhook_url, json=payload, timeout=15)
        r.raise_for_status()
    except Exception as exc:
        print(f"Failed to send Discord alert: {exc}")


def run_scraper(
    db_path: pathlib.Path = DEFAULT_DB_PATH,
    no_alerts: bool = False,
    limit: int = None,
    workers: int = MAX_WORKERS,
) -> dict:
    load_env()
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL")

    conn = init_db(db_path)
    started = time.time()

    print(f"Fetching {LISTING_URL}...")
    try:
        r = get_session().get(LISTING_URL, timeout=REQUEST_TIMEOUT)
        r.raise_for_status()
        landing_items = parse_landing_page(r.text, BASE_URL)
    except Exception as exc:
        print(f"Failed to fetch listing page: {exc}")
        conn.close()
        return {"ok": False, "error": str(exc)}

    if not landing_items:
        print("No inventory items parsed from landing page; aborting to avoid false deletions.")
        conn.close()
        return {"ok": False, "error": "empty_landing_page"}

    partial_run = False
    if limit is not None and limit > 0:
        landing_items = landing_items[:limit]
        partial_run = True

    print(f"Found {len(landing_items)} watch listings. Fetching detail pages...")

    fetched_items = []
    failed_urls = set()

    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(fetch_detail_item, item): item for item in landing_items}
        for future in as_completed(futures):
            item = futures[future]
            parsed, err = future.result()
            if err:
                print(f"Warning: failed to fetch detail page ({err})")
                failed_urls.add(item["url"])
            else:
                fetched_items.append(parsed)

    now = datetime.now(timezone.utc).isoformat()
    cursor = conn.cursor()
    cursor.execute("SELECT id, title, vendor, price, compare_at_price, url, image_url, status FROM listings WHERE status = 'active'")
    db_active_items = {row["id"]: dict(row) for row in cursor.fetchall()}

    seen_ids = set()
    stats = {
        "ok": True,
        "total_landing": len(landing_items),
        "fetched": len(fetched_items),
        "failed": len(failed_urls),
        "new": 0,
        "updated": 0,
        "price_drops": 0,
        "sold": 0,
        "deleted": 0,
    }

    for item in fetched_items:
        p_id = item["id"]
        title = item["title"]
        vendor = item["vendor"]
        price = item["price"]
        scraped_compare = item["compare_at_price"]
        msrp = item["msrp"]
        sku = item["sku"]
        specs = item["specs"]
        url = item["url"]
        image_url = item["image_url"]
        status = item["status"]

        seen_ids.add(p_id)

        cursor.execute("SELECT * FROM listings WHERE id = ?", (p_id,))
        row = cursor.fetchone()

        if not row:
            print(f"New item found: {title} ({format_price(price)})")
            stats["new"] += 1
            cursor.execute(
                """
                INSERT INTO listings (
                    id, title, vendor, price, compare_at_price, msrp, sku, specs,
                    url, image_url, status, first_seen, status_updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    p_id, title, vendor, price, scraped_compare, msrp, sku, specs,
                    url, image_url, status, now, now,
                ),
            )
            cursor.execute(
                "INSERT INTO price_history (listing_id, price, compare_at_price, timestamp) VALUES (?, ?, ?, ?)",
                (p_id, price, scraped_compare, now),
            )

            if status == "active":
                sku_line = f"\n**SKU:** #{sku}" if sku else ""
                if scraped_compare and price is not None and scraped_compare > price:
                    title_text = "🚨 New Porcello Watch Alert (On Special!)"
                    desc_text = (
                        f"**{title}**\n\n"
                        f"**Price:** ~~{format_price(scraped_compare)}~~ **{format_price(price)}**\n"
                        f"**Brand:** {vendor}{sku_line}"
                    )
                else:
                    title_text = "🚨 New Porcello Watch Alert"
                    desc_text = (
                        f"**{title}**\n\n"
                        f"**Price:** {format_price(price)}\n"
                        f"**Brand:** {vendor}{sku_line}"
                    )

                embed = {
                    "title": title_text,
                    "description": desc_text,
                    "url": url,
                    "color": 3447003,  # Blue
                    "image": {"url": image_url},
                    "timestamp": now,
                }
                send_discord_alert(embed, webhook_url, no_alerts=no_alerts)
        else:
            db_status = row["status"]
            db_price = row["price"]
            db_compare = row["compare_at_price"]
            needs_update = False

            # Determine effective compare_at_price:
            # 1) Explicit sale price from page wins.
            # 2) If price dropped below previous DB price, preserve old high price as compare_at_price.
            # 3) If price is unchanged and DB already had a higher compare_at_price, keep it.
            # 4) If price rose to or above DB compare_at_price, clear compare_at_price.
            effective_compare = scraped_compare
            price_dropped = (
                price is not None
                and db_price is not None
                and price < db_price
            )
            if effective_compare is None:
                if price_dropped:
                    effective_compare = max(db_compare or 0.0, db_price)
                elif (
                    db_compare is not None
                    and price is not None
                    and db_compare > price
                ):
                    effective_compare = db_compare

            if db_status != status:
                print(f"Status changed for {title}: {db_status} -> {status}")
                needs_update = True
                if status == "sold":
                    stats["sold"] += 1
                    embed = {
                        "title": "🛑 Porcello Watch Sold",
                        "description": f"**{title}** has sold!\n\n**Last Known Price:** {format_price(price if price is not None else db_price)}",
                        "url": url,
                        "color": 15158332,  # Red
                        "thumbnail": {"url": image_url},
                        "timestamp": now,
                    }
                    send_discord_alert(embed, webhook_url, no_alerts=no_alerts)

            price_changed = (db_price != price) or (db_compare != effective_compare)
            if price_changed:
                print(f"Price/Special changed for {title}: {format_price(db_price)} -> {format_price(price)}")
                needs_update = True
                cursor.execute(
                    "INSERT INTO price_history (listing_id, price, compare_at_price, timestamp) VALUES (?, ?, ?, ?)",
                    (p_id, price, effective_compare, now),
                )

                became_special = (
                    status == "active"
                    and price is not None
                    and (
                        price_dropped
                        or (effective_compare is not None and effective_compare > price and not db_compare)
                    )
                )
                if became_special:
                    stats["price_drops"] += 1
                    old_price = effective_compare if effective_compare and effective_compare > price else db_price
                    embed = {
                        "title": "💸 Porcello Watch on Special! 💸",
                        "description": (
                            f"**{title}**\n\n"
                            f"**Price Drop:** ~~{format_price(old_price)}~~ **{format_price(price)}**\n"
                            f"**Brand:** {vendor}"
                        ),
                        "url": url,
                        "color": 16766720,  # Yellow/Gold
                        "image": {"url": image_url},
                        "timestamp": now,
                    }
                    send_discord_alert(embed, webhook_url, no_alerts=no_alerts)

            metadata_changed = (
                row["title"] != title
                or row["vendor"] != vendor
                or row["sku"] != sku
                or row["msrp"] != msrp
                or row["image_url"] != image_url
                or row["url"] != url
            )

            if needs_update:
                stats["updated"] += 1
                cursor.execute(
                    """
                    UPDATE listings
                    SET title = ?, vendor = ?, price = ?, compare_at_price = ?,
                        msrp = ?, sku = ?, specs = ?, url = ?, image_url = ?,
                        status = ?, status_updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        title, vendor, price, effective_compare,
                        msrp, sku, specs, url, image_url,
                        status, now, p_id,
                    ),
                )
            elif metadata_changed:
                cursor.execute(
                    """
                    UPDATE listings
                    SET title = ?, vendor = ?, msrp = ?, sku = ?, specs = ?, url = ?, image_url = ?
                    WHERE id = ?
                    """,
                    (title, vendor, msrp, sku, specs, url, image_url, p_id),
                )

    # Check active listings that disappeared from the Mens catalog (skip on --limit partial runs)
    if not partial_run:
        for db_id, db_item in db_active_items.items():
            if db_id in seen_ids:
                continue
            if db_item["url"] in failed_urls:
                # Transient fetch failure on this run — do not mark deleted
                continue

            new_status = check_missing_item_status(db_item["url"])
            print(f"Item {db_id} ({db_item['title']}) left active catalog -> {new_status}")
            cursor.execute(
                "UPDATE listings SET status = ?, status_updated_at = ? WHERE id = ?",
                (new_status, now, db_id),
            )
            if new_status == "sold":
                stats["sold"] += 1
                embed = {
                    "title": "🛑 Porcello Watch Sold",
                    "description": f"**{db_item['title']}** has sold!\n\n**Last Known Price:** {format_price(db_item['price'])}",
                    "url": db_item["url"],
                    "color": 15158332,  # Red
                    "thumbnail": {"url": db_item["image_url"]},
                    "timestamp": now,
                }
                send_discord_alert(embed, webhook_url, no_alerts=no_alerts)
            else:
                stats["deleted"] += 1

    conn.commit()
    conn.close()

    elapsed = time.time() - started
    print(
        f"Scrape complete in {elapsed:.1f}s — "
        f"fetched={stats['fetched']}/{stats['total_landing']}, "
        f"new={stats['new']}, updated={stats['updated']}, "
        f"drops={stats['price_drops']}, sold={stats['sold']}, deleted={stats['deleted']}."
    )
    return stats


def main():
    parser = argparse.ArgumentParser(description="Scrape Porcello Jewelers Men's Watches.")
    parser.add_argument("--db", type=pathlib.Path, default=DEFAULT_DB_PATH, help="SQLite DB path")
    parser.add_argument("--no-alerts", action="store_true", help="Skip sending Discord webhook alerts")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of detail pages fetched (smoke testing)")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Concurrent detail page fetch workers")
    args = parser.parse_args()

    run_scraper(db_path=args.db, no_alerts=args.no_alerts, limit=args.limit, workers=args.workers)


if __name__ == "__main__":
    main()
