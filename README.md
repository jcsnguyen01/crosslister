# Crosslister

**Photograph something once, sell it everywhere.** Crosslister is a personal resale tool: snap photos on your phone, and it removes the background, writes listings for **eBay, Depop, Grailed and Facebook Marketplace**, suggests a price, posts them after you approve, takes the item down everywhere else when it sells, and keeps a sales ledger with fees and profit.

I built it for my own clothing resale, which I've done since 2020, because listing every item four times by hand was the slowest part of selling.

![Crosslister on a phone: inventory, an item listed on three sites, and adding a new item](docs/screenshots/phone.png)

## What it does

| | |
|---|---|
| **Photos → listings** | Upload from the phone camera. The main photo gets a clean white background (on-device, with `rembg`). Claude reads the photos and notes, identifies brand, size, material and condition, and writes a listing in each site's own style (eBay's 80-character titles, Depop's hashtags, Grailed's designer fields). Anything it isn't sure about is flagged for review, not guessed. |
| **Pricing** | Suggests a price and a range, with a short explanation, using comparable live eBay listings (eBay Browse API) when available. |
| **Human approval** | Nothing goes online until I approve the item and OK the batch. |
| **Posting** | eBay through its official REST APIs (Inventory, Account, Fulfillment). Depop, Grailed and Facebook have no public listing API, so an AI browser agent (Claude in Chrome) fills the sell forms in my own logged-in browser at human pace. It never handles passwords and stops at any captcha or block. |
| **Sold → take it down everywhere** | Marking an item sold ends the eBay listing through the API and queues the other sites for removal, so nothing gets sold twice. |
| **Sales ledger** | Sales come in from eBay's order list and from sale-notification emails (read-only Gmail). Each is matched to its item, then recorded after confirmation. I backfilled 140+ past sales from 2020 on, with per-platform fees, profit, yearly totals and a CSV export. |
| **Works anywhere** | A phone-first web app (installable to the home screen) that also works on desktop. It runs on my Mac and is reachable privately from anywhere over Tailscale. |

![Sales ledger (demo data)](docs/screenshots/sales.png)

<details>
<summary>More screenshots</summary>

![Inventory with stats, filters and search](docs/screenshots/inventory.png)
![Item page: where it's listed and what to do next](docs/screenshots/item.png)

</details>

*Screenshots use demo data.*

## How it's built

- **Backend:** Python 3.12, FastAPI, SQLModel/SQLite, Jinja templates. No front-end framework: plain HTML and CSS with a little JavaScript, designed phone-first with a dark theme.
- **AI:** Anthropic Claude API (vision) for identifying items and writing listings. Claude Code skills drive the browser agent (`.claude/skills/post-listings`) and the sales import (`.claude/skills/check-sales`).
- **Integrations:** eBay OAuth and REST APIs (sandbox first, then production), Gmail (read-only), and a posting queue CLI (`app/queue.py`, `app/sales_import.py`) that the agent uses to report what it did.
- **Images:** `rembg` background removal; resizing and white canvas with Pillow.
- **Ops:** a macOS LaunchAgent keeps it running, and Tailscale gives private remote access.

```
app/
  routes/       pages: inventory, item review, posting queue, sales, settings
  services/     photo pipeline, Claude listing writer, pricing, sales import
  platforms/    eBay API client; form notes for Depop, Grailed, Facebook
  queue.py      posting queue the browser agent works from
  sales_import.py  matches sale emails and eBay orders to items
.claude/skills/ instructions for the AI agent (post listings, check sales)
```

## Design choices

- **The human approves everything that leaves the app:** posts, take-downs and imported sales.
- **No scraping tricks:** no stored passwords, no captcha bypassing, no stealth browsers. Where a site has no API, the agent works in my own browser session, at human pace, and stops if it's blocked.
- **Uncertainty is shown, not hidden:** low-confidence details are highlighted, and missing fees or measurements are left blank rather than invented.
- **Secrets stay local:** API keys live in `.env`, and the database, photos and sales stay in `data/`. Neither is committed.

## How I built it

I built this with **Claude Code** (AI-assisted development). I defined the product and its rules, made the design calls, tested every phase against real listings and real sales, and shaped it through feedback across six phases: upload and AI listings → eBay API → browser-agent posting → sold flow and ledger → UI redesign → automatic sales import.

## Run it yourself

See **[docs/GUIDE.md](docs/GUIDE.md)** for setup (Python with `uv`, an Anthropic API key, optional eBay developer keys) and a walkthrough of every feature.

```bash
uv sync
cp .env.example .env   # add your ANTHROPIC_API_KEY
uv run python -m app.main   # then open http://localhost:8000
```

*Selling sites' terms change. Use the browser-agent features at your own discretion and respect each site's rules.*
