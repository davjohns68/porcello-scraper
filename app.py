#!/usr/bin/env python3
from contextlib import closing
import pathlib
import sqlite3
import sys
from flask import Flask, render_template_string, request

HERE = pathlib.Path(__file__).resolve().parent
DB_PATH = HERE / "porcello.db"
__version__ = "0.0.3"

app = Flask(__name__)


def get_db():
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>Porcello Men's Watch Monitor</title>
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;800&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg-color: #0f172a;
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
            --card-bg: rgba(30, 41, 59, 0.7);
            --card-border: rgba(255, 255, 255, 0.1);
            --accent: #3b82f6;
            --success: #10b981;
            --danger: #ef4444;
        }
        body {
            background: linear-gradient(135deg, #0f172a 0%, #1e1b4b 100%);
            color: var(--text-main);
            font-family: 'Inter', sans-serif;
            margin: 0;
            padding: 2rem;
            min-height: 100vh;
        }
        h1 {
            font-weight: 800;
            font-size: 2.5rem;
            margin-bottom: 0.5rem;
            background: -webkit-linear-gradient(#60a5fa, #a78bfa);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }
        .header {
            margin-bottom: 2rem;
            text-align: center;
        }
        .grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
            gap: 1.5rem;
            max-width: 1400px;
            margin: 0 auto;
        }
        .card {
            background: var(--card-bg);
            border: 1px solid var(--card-border);
            border-radius: 16px;
            overflow: hidden;
            backdrop-filter: blur(10px);
            transition: transform 0.2s, box-shadow 0.2s;
            display: flex;
            flex-direction: column;
        }
        .card:hover {
            transform: translateY(-5px);
            box-shadow: 0 10px 25px rgba(0,0,0,0.5);
        }
        .card-img-wrapper {
            position: relative;
            padding-top: 100%;
            background: #fff;
        }
        .card-img {
            position: absolute;
            top: 0; left: 0; right: 0; bottom: 0;
            width: 100%; height: 100%;
            object-fit: contain;
            padding: 1rem;
            box-sizing: border-box;
            transition: transform 0.3s;
        }
        .card:hover .card-img {
            transform: scale(1.05);
        }
        .badge {
            position: absolute;
            top: 10px; right: 10px;
            padding: 4px 10px;
            border-radius: 12px;
            font-size: 0.75rem;
            font-weight: 600;
            text-transform: uppercase;
            box-shadow: 0 2px 5px rgba(0,0,0,0.2);
            z-index: 10;
        }
        .badge-active { background: var(--success); color: white; }
        .badge-sold { background: var(--danger); color: white; }
        .badge-deleted { background: #64748b; color: white; }
        .card-body {
            padding: 1.25rem;
            flex-grow: 1;
            display: flex;
            flex-direction: column;
        }
        .meta-row {
            display: flex;
            justify-content: space-between;
            align-items: baseline;
            gap: 0.5rem;
            margin-bottom: 0.25rem;
        }
        .vendor {
            font-size: 0.8rem;
            color: var(--accent);
            text-transform: uppercase;
            letter-spacing: 1px;
            font-weight: 600;
        }
        .sku {
            font-size: 0.72rem;
            color: var(--text-muted);
            font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        }
        .title {
            font-size: 1.05rem;
            font-weight: 600;
            margin-bottom: 1rem;
            line-height: 1.4;
            flex-grow: 1;
        }
        .title a {
            color: var(--text-main);
            text-decoration: none;
        }
        .title a:hover {
            text-decoration: underline;
        }
        .price-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-top: 1px solid var(--card-border);
            padding-top: 1rem;
            margin-top: auto;
        }
        .price {
            font-size: 1.25rem;
            font-weight: 800;
        }
        .msrp {
            font-size: 0.75rem;
            color: var(--text-muted);
        }
        .date {
            font-size: 0.75rem;
            color: var(--text-muted);
        }
        .nav-tabs {
            display: flex;
            justify-content: center;
            flex-wrap: wrap;
            gap: 1rem;
            margin-bottom: 2rem;
        }
        .nav-tabs a {
            padding: 0.5rem 1.5rem;
            border-radius: 20px;
            text-decoration: none;
            color: var(--text-main);
            background: rgba(255,255,255,0.1);
            font-weight: 600;
            transition: background 0.2s, transform 0.1s;
        }
        .nav-tabs a:hover {
            background: rgba(255,255,255,0.2);
        }
        .nav-tabs a.active {
            background: var(--accent);
            box-shadow: 0 4px 15px rgba(59, 130, 246, 0.4);
            transform: translateY(-2px);
        }
        .nav-tabs a.tab-special {
            border: 1px solid rgba(234, 179, 8, 0.45);
        }
        .nav-tabs a.tab-special:hover {
            background: rgba(234, 179, 8, 0.25);
        }
        .nav-tabs a.tab-special.active {
            background: #eab308;
            color: #0f172a;
            border-color: #eab308;
            box-shadow: 0 4px 15px rgba(234, 179, 8, 0.4);
        }
    </style>
</head>
<body>

<div class="header">
    <h1>Porcello Men's Watch Monitor</h1>
    <p style="color: var(--text-muted);">Tracking Porcello Jewelers Pre-Owned Men's Watch Inventory</p>
</div>

<div class="nav-tabs">
    <a href="?status=active" class="{% if current_status == 'active' %}active{% endif %}">Active ({{ counts.active }})</a>
    <a href="?status=special" class="tab-special {% if current_status == 'special' %}active{% endif %}">Special ({{ counts.special }})</a>
    <a href="?status=sold" class="{% if current_status == 'sold' %}active{% endif %}">Sold ({{ counts.sold }})</a>
    <a href="?status=deleted" class="{% if current_status == 'deleted' %}active{% endif %}">Deleted ({{ counts.deleted }})</a>
</div>

<div class="grid">
    {% for row in listings %}
    {% set is_special = ('compare_at_price' in row.keys() and row['compare_at_price'] is not none and row['price'] is not none and row['compare_at_price'] > row['price']) %}
    <div class="card">
        <div class="card-img-wrapper">
            <img src="{{ row['image_url'] }}" alt="Watch Image" class="card-img" loading="lazy">
            {% if row['status'] == 'active' %}
                <span class="badge badge-active">Active</span>
            {% elif row['status'] == 'sold' %}
                <span class="badge badge-sold">Sold</span>
            {% else %}
                <span class="badge badge-deleted">Deleted</span>
            {% endif %}
            {% if is_special %}
                <span class="badge badge-special" style="top: 38px; background: #eab308; color: black;">Special</span>
            {% endif %}
        </div>
        <div class="card-body">
            <div class="meta-row">
                <span class="vendor">{{ row['vendor'] or 'Watch' }}</span>
                {% if 'sku' in row.keys() and row['sku'] %}
                <span class="sku">#{{ row['sku'] }}</span>
                {% endif %}
            </div>
            <div class="title"><a href="{{ row['url'] }}" target="_blank" rel="noopener">{{ row['title'] }}</a></div>
            <div class="price-row">
                {% if is_special %}
                <div style="display: flex; flex-direction: column;">
                    <span style="text-decoration: line-through; color: var(--text-muted); font-size: 0.85rem;">${{ "{:,.2f}".format(row['compare_at_price']) }}</span>
                    <span class="price" style="color: var(--danger);">${{ "{:,.2f}".format(row['price']) }}</span>
                </div>
                {% elif row['price'] is not none %}
                <div style="display: flex; flex-direction: column;">
                    <span class="price">${{ "{:,.2f}".format(row['price']) }}</span>
                    {% if 'msrp' in row.keys() and row['msrp'] %}
                    <span class="msrp">MSRP ${{ "{:,.0f}".format(row['msrp']) }}</span>
                    {% endif %}
                </div>
                {% else %}
                <span class="price" style="font-size: 1rem; color: var(--text-muted);">Call for Price</span>
                {% endif %}
                <span class="date">{{ row['status_updated_at'][:10] if row['status_updated_at'] else 'Unknown' }}</span>
            </div>
        </div>
    </div>
    {% else %}
    <p style="text-align: center; width: 100%; color: var(--text-muted); grid-column: 1 / -1;">
        No watches found in this category.
    </p>
    {% endfor %}
</div>

</body>
</html>
"""


@app.route("/")
def index():
    status = request.args.get("status", "active")
    if status not in ("active", "special", "sold", "deleted"):
        status = "active"

    counts = {"active": 0, "special": 0, "sold": 0, "deleted": 0}
    listings = []

    if not DB_PATH.exists():
        print(f"Database not found at {DB_PATH}", file=sys.stderr, flush=True)
        return render_template_string(TEMPLATE, listings=listings, counts=counts, current_status=status)

    try:
        with closing(get_db()) as conn:
            cursor = conn.cursor()

            cursor.execute("SELECT status, count(*) as count FROM listings GROUP BY status")
            counts_raw = cursor.fetchall()
            for row in counts_raw:
                if row["status"] in counts:
                    counts[row["status"]] = row["count"]

            cursor.execute(
                """
                SELECT count(*) FROM listings
                WHERE status = 'active'
                  AND price IS NOT NULL
                  AND compare_at_price IS NOT NULL
                  AND compare_at_price > price
                """
            )
            counts["special"] = cursor.fetchone()[0]

            if status == "special":
                cursor.execute(
                    """
                    SELECT * FROM listings
                    WHERE status = 'active'
                      AND price IS NOT NULL
                      AND compare_at_price IS NOT NULL
                      AND compare_at_price > price
                    ORDER BY status_updated_at DESC, first_seen DESC
                    """
                )
            else:
                cursor.execute(
                    "SELECT * FROM listings WHERE status = ? ORDER BY status_updated_at DESC, first_seen DESC",
                    (status,),
                )
            listings = cursor.fetchall()
    except sqlite3.OperationalError as exc:
        print(f"SQLite error reading {DB_PATH}: {exc}", file=sys.stderr, flush=True)
        counts = {"active": 0, "special": 0, "sold": 0, "deleted": 0}
        listings = []

    return render_template_string(TEMPLATE, listings=listings, counts=counts, current_status=status)


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5003)
