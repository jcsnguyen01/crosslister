# Crosslister: setup and user guide

A personal tool for selling clothes and items. Take photos on your phone and upload them. The app removes the main photo's background, has Claude write listings for eBay, Depop, Grailed and Facebook Marketplace, suggests a price, and lets you review and edit everything.

It runs on your Mac. You use it from your phone's browser over your home Wi-Fi.

**Status:** Phases 1-4 are built: upload, background removal, listing generation, pricing, review/approve (1); posting to eBay, sandbox first (2); Claude posting to Depop, Grailed and Facebook Marketplace from your Chrome (3, 4); and the Sold flow with a sales record (4). Nothing is ever posted until you press a Post button on an approved item or OK the list in chat.

---

## Setup (one time)

You need Python tooling called **uv**. It's already installed on this Mac at `~/Library/Python/3.9/bin/uv`. To be able to type just `uv`, run this once and then open a new Terminal window:

```bash
echo 'export PATH="$HOME/Library/Python/3.9/bin:$PATH"' >> ~/.zshrc
```

1. **Go to the project folder**
   ```bash
   cd ~/Claude/crosslister
   ```

2. **Install the libraries** (uv reads `pyproject.toml` and sets up Python 3.12 just for this project)
   ```bash
   uv sync
   ```

3. **Create your settings file**
   ```bash
   cp .env.example .env
   open -e .env
   ```
   Fill in:
   - `ANTHROPIC_API_KEY`: from https://console.anthropic.com → Settings → API keys. You'll need some credit on the account. Each item costs a few cents.
   - `APP_PASSCODE`: anything you'll remember.
   - `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` (optional): your **production** keyset from https://developer.ebay.com → Application Keys. These turn on real price comps.

## Running it

```bash
cd ~/Claude/crosslister
uv run python -m app.main
```

It prints two addresses:
- **On this Mac:** http://localhost:8000
- **On your phone:** `http://192.168.x.x:8000`. Your phone must be on the same Wi-Fi.

The first time, macOS may ask whether to allow incoming connections. Click **Allow**, or your phone can't connect.

Stop the app with **Ctrl+C** in Terminal.

**Tip:** in Safari on your phone, tap Share → **Add to Home Screen** so it opens like an app.

## How to use it

1. Tap **+ New item**, choose photos, tap one to make it the **main** photo, and add notes (size, flaws, what you paid).
2. Tap **Create listing**. The page updates itself while it works (usually under a minute; the first one is slower because the background-removal model downloads, about 180 MB).
3. Review:
   - **Photos:** compare the original and the white-background version. Pick the one to use.
   - **Check these before approving:** anything Claude wasn't sure about (brand, size, authenticity).
   - **Price:** suggested price, range, reasoning, and the eBay comps it used.
   - **Listings:** all four platforms side by side (swipe sideways on your phone). Edit anything.
4. **Save** keeps your edits. **Approve** marks it ready to post.
5. **Post to eBay** (in the Post box under the listings) uploads the photos and publishes the eBay listing. **End eBay listing** takes it down.

## It starts by itself

Crosslister starts automatically when you log in to your Mac, and restarts itself if it
crashes (set up 2026-12-08 with a macOS "LaunchAgent":
`~/Library/LaunchAgents/com.crosslister.app.plist`). You don't need to run
`uv run python -m app.main` any more; doing so now just says port 8000 is busy.

Restart it (after changing `.env` or the code):
```bash
launchctl kickstart -k gui/$(id -u)/com.crosslister.app
```
See what it's doing (errors show up here):
```bash
tail -f ~/Claude/crosslister/data/logs/crosslister.log
```
Turn auto-start off for good:
```bash
launchctl bootout gui/$(id -u)/com.crosslister.app && rm ~/Library/LaunchAgents/com.crosslister.app.plist
```

## Using it away from home (Tailscale)

Tailscale is a free app that links your own devices privately, so your phone can reach
Crosslister on your Mac from anywhere (cellular, work...). Only devices signed in to your
Tailscale account can open it.

1. Install Tailscale on the Mac and the phone and sign in to both with the same account

2. On your phone, with Tailscale switched on, open
   **http://&lt;your-mac-name&gt;:8000** (the Settings tab in Crosslister shows the exact address), then Share → Add to Home Screen.
3. It only works while the Mac is **awake** and Crosslister is **running**. A closed
   MacBook lid puts it to sleep. To stop it sleeping when the screen turns off:
   System Settings → Battery → Options → "Prevent automatic sleeping on power adapter
   when the display is off" (keep it plugged in).

Never use Tailscale "Funnel" with Crosslister: that would put it on the public internet,
and the passcode is currently off.

## eBay posting setup (Phase 2)

You do this once. Start with the **sandbox**: eBay's fake test site, where nothing is real and nobody can buy.

**A. Get a developer account**
1. Sign up at https://developer.ebay.com (free; approval can take up to a day).
2. Go to **Application Keys**. Create a keyset for **Sandbox** (and later **Production**).
   Production keys ask you about "Marketplace Account Deletion" notifications. Since this app stores no eBay user data, you can choose the **exemption** option.

**B. Make a sandbox test user**
On developer.ebay.com, open **Sandbox → Test Users** and create one. You sign in to the sandbox with this user, never your real eBay login.

**C. Set up the sign-in link (RuName)**
1. Application Keys → next to your Sandbox keyset, click **User Tokens**.
2. Under "Get a Token from eBay via Your Application", add an eBay Redirect URL. eBay gives it a name like `Your_Name-YourApp-SBX-abc-xyz`. That name is the **RuName**.
3. For its **Your auth accepted URL**, enter `http://localhost:8000/ebay/callback` if eBay allows it. If eBay insists on `https`, leave its default. You'll copy the address from eBay's "thank you" page instead (step E).

**D. Put the keys in `.env`** (open it in TextEdit like before), then restart the app:
```
EBAY_POST_TO=sandbox
EBAY_SANDBOX_CLIENT_ID=      (App ID)
EBAY_SANDBOX_CLIENT_SECRET=  (Cert ID)
EBAY_SANDBOX_RUNAME=         (the RuName from step C)
```

**E. In the app: top bar → eBay**
1. **Connect eBay.** Sign in with the sandbox test user and press Agree. If you land on an eBay "thank you" page instead of back in the app, copy that page's whole web address. Paste it into "Finish connecting".
2. **Policies:** press "Make test policies for me", then pick them and Save.
3. **Ship-from location:** city, state, ZIP and phone (eBay requires these).

**F. Post a test**
Open an item, fill in the **eBay category number**, Approve it, then press **Post to eBay**.
- **Suggest** fills in the category number automatically, but it needs your production keys (`EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET`).
- Without production keys, type a number yourself. Examples: 155183 is Men's Sweats & Hoodies, 57990 is Men's Casual Button-Down Shirts, 53159 is Women's Tops.

You get a link to the listing on sandbox.ebay.com.

**G. Going live**
1. Do steps A–E again with the **Production** keyset, a production RuName and your real eBay account.
   Use your real policies from Seller Hub. Choose a flat-rate or free shipping policy, because calculated shipping needs package weights that the app doesn't send yet.
2. Set `EBAY_POST_TO=production` and fill in `EBAY_RUNAME`.
3. Restart the app.

The settings page always shows which one you're posting to.

**Safety notes**
- The app never sees your eBay password. You sign in on eBay's own page, and eBay gives the app a token. The token is saved in `data/crosslister.db`, which is never committed.
- The token lasts about 18 months. You can revoke it any time in your eBay account settings.
- Posting only happens when you press **Post to eBay** on an approved item, and it asks you to confirm first.

## Depop, Grailed and Facebook (Phases 3-4): Claude posts for you

Depop and Grailed have no API for regular sellers. They also block browsers that are remote-controlled by automation tools. We tried that and both showed a "403 Forbidden" page.

So Claude posts them for you from **your own Chrome**, where you're already logged in, using **Claude in Chrome**.

**One-time setup**
1. Install Claude in Chrome (https://claude.ai/chrome) in your normal Chrome and sign in with your Claude account.
2. In that Chrome, log in to Depop and Grailed as usual.

**Posting**
1. Approve items in Crosslister, from your phone or the Mac. The dashboard's **Ready to post** box counts what's waiting.
2. Tell Claude **"post my listings"**. Do this in a Claude Code session in this folder, or from the Claude app on your phone with Remote Control on. The Mac must be awake with Chrome open.
3. Claude shows the list (item, site, price) and waits for your OK. Then it posts each one: it uploads the photos, fills in the form and presses Post. After each one, the item page shows "listed" with a link.

Claude follows a saved routine: `.claude/skills/post-listings/SKILL.md`. It:
- never touches passwords
- stops at any captcha or block
- posts only what you confirmed in the chat

There's a small risk, since the sites' rules don't allow automated tools. Posting one at a time, with you confirming the batch, keeps it low.

**Using another AI browser (Polar, etc.) or posting by hand: the Post page**
The **Post** button in the top bar opens `/post`. It shows every item waiting for Depop or Grailed, with:
- the photos in order, which you can tap to save; their file paths on the Mac are listed too
- every field, each with a **Copy** button
- a link to the site's sell page
- a **Mark as posted** box for the new listing's address

It also has a short "Instructions for an AI browser" section. To use an AI browser like Polar:
1. Log in to Crosslister in that browser once with your passcode.
2. Log in to Depop and Grailed in it too.
3. Tell it: *"Open localhost:8000/post and post each item, following the instructions on the page. Ask me before pressing Post."*

The same page works on your phone for posting by hand: copy each field, paste it into the Depop or Grailed app, then tap Mark as posted.

**Under the hood**
Claude reads and updates the queue with:
```
uv run python -m app.queue list
uv run python -m app.queue posted <listing_id> <url>
```
`list` makes posting-size copies of the photos in `data/posting/`.

If you post something yourself, use **Posted it yourself? → Mark as posted** on the item page.

## When something sells (Phase 4)

1. Open the item and scroll to **Sold it?** Pick where it sold, check the price, and add
   fees, shipping and what you paid if you know them (you can fill them in later).
2. Press **Sold it**. Crosslister records the sale and takes the item down everywhere else:
   - **eBay** ends right away (it has an API). If that fails, the item page says so, with an
     **End eBay listing now** button and an **I ended it on eBay myself** button.
   - **Depop, Grailed, Facebook** listings that are live get marked **take down**. Tell Claude
     **"remove my sold listings"** (or just "post my listings": it always removes first), or
     delete them yourself and press **It's been removed** on the item page or the Post page.
   - Listings that were never posted are just dropped from the queue.
3. Your totals are on the **Sales** page (profit, by site, this month), and **Download
   spreadsheet** gives you a CSV file for Numbers, Excel or Google Sheets.

Other buttons: **Undo sale** (tapped Sold by mistake, or the buyer cancelled) and **Not selling
it any more: take it down everywhere** (no sale recorded; **Put back on sale** reverses it).
Sold items can't be deleted, so your sales record stays complete.

Under the hood Claude uses `uv run python -m app.queue delists`, `removed <id>` and
`remove-failed <id> "<reason>"`.

## Where things are stored

- `data/crosslister.db`: the database (every item, listing, price and status)
- `data/photos/<item number>/`: your photos and the white-background versions

Back up the `data/` folder if you care about your history. It's not in git.

## Project layout

```
app/
  main.py            starts the web server and checks the passcode
  config.py          reads .env
  db.py              database tables (Item, Photo, Listing)
  routes/            the pages: login, dashboard, upload, review
  services/
    photos.py        saving photos, background removal, white canvas
    listing_ai.py    the Claude calls and the prompts
    pricing.py       eBay comparable listings
    pipeline.py      runs the steps in order after an upload
  platforms/         one module per selling site
    ebay.py          eBay sign-in, photo upload, listing, ending
    sites.py         Depop/Grailed form notes (sell page, condition wording, photo limits)
  queue.py           the posting queue command Claude uses
  routes/ebay_settings.py   the eBay settings page
  templates/         HTML pages
  static/style.css   styling
```

## Troubleshooting

- **Phone can't connect:** same Wi-Fi? Check System Settings → Network → Firewall, and make sure Python is allowed.
- **"Claude API key missing or invalid":** check `ANTHROPIC_API_KEY` in `.env`, then restart the app.
- **Bad cutout:** tap **Use original**. Cutouts work best with the item on a plain, contrasting background.
- **Wrong details:** fix them on the review page, or press **Regenerate listings** after adding notes.

## Note on this Mac

This is an Intel Mac. Some libraries have stopped publishing Intel builds, so `pyproject.toml` pins three of them (`onnxruntime`, `numba`, `llvmlite`) to the last versions that still support Intel. Don't upgrade those three.
