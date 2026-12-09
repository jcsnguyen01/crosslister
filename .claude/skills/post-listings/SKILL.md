---
name: post-listings
description: Post the user's approved Crosslister listings to Depop, Grailed and Facebook Marketplace from their own Chrome using Claude in Chrome, and remove listings for items that sold elsewhere. Use when the user says "post my listings", "post to Depop/Grailed/Facebook", "list my approved items", "remove my sold listings", "take down sold items", or similar.
---

# Post my listings

Crosslister (this project) holds approved listings that have no API for posting
(Depop, Grailed, Facebook Marketplace), and live listings that must come down
because the item sold on another site. You post them from the user's own Chrome with the Claude in Chrome
tools (`mcp__claude-in-chrome__*`), where the user is already logged in.

Explain what you're doing in plain words as you go: the user is not technical.

## Ground rules (from the user; never relax them)

- Never type, read or store passwords. If a site shows a login page, stop and ask the
  user to log in themselves in that Chrome tab, then continue.
- Never try to get past a captcha, "are you human" check, "Forbidden"/403 page, or any
  block. Stop posting to that site at once, run `failed` for that listing with what
  you saw, and tell the user. Don't retry that site in this session.
- Post only what the user confirmed in this chat (step 2). Nothing else.
- Human pace: one item at a time, one tab, no rapid-fire actions.
- If the form needs something the listing doesn't have (e.g. shipping choice, a
  required field with no good match), ask the user rather than guessing.

## Steps

**Always do take-downs first** (section "Taking down sold items" below), even if
the user only said "post my listings": an item that sold elsewhere but is still live
can be bought twice. If `delists` is empty, go straight to posting.

All commands run from the `crosslister` folder (the one holding `pyproject.toml`).
`uv` may not be on PATH: it's at `~/Library/Python/3.9/bin/uv`.

1. **Read the queue.**
   `uv run python -m app.queue list` (or `list depop` / `list grailed`)
   It prints JSON: one entry per listing with `listing_id`, `site_name`, `sell_url`,
   `title`, `description` (Depop's already has hashtags), `price`, `brand`, `size`,
   `color`, `condition` (already in the site's own wording), `measurements`, `flaws`,
   and `photos` (full paths to posting-size copies, main photo first).
   If it's empty, say so and stop.

2. **Get the user's OK.** Show a short list: item, site, price. Ask them to confirm.
   Wait for a clear yes. They may drop items or change a price; respect that.

3. **Check Chrome.** `list_connected_browsers`. If none, tell the user to install
   Claude in Chrome (claude.ai/chrome) and sign in, then stop. Then `tabs_context_mcp`
   and open a new tab for the work.

4. **For each confirmed listing, one at a time:**
   1. `uv run python -m app.queue start <listing_id>` (the app shows "Claude is posting").
   2. Open its `sell_url`. Read the page. Login page → rule above. Block/captcha → rule above.
   3. Photos: find the file input (`find` "file" / `read_page`) and upload with
      `file_upload` using the `photos` paths, in order. Don't click the upload button
      (that opens a file picker you can't use). If the 10 MB limit is hit, upload in
      two calls.
   4. Fill each field from the listing: description, price, brand, size, condition,
      color, category (pick the closest match; for Grailed the title goes in "Item name").
      For dropdowns, pick the option that matches; if none clearly does, ask the user.
   5. Shipping: use what the site already has saved for the user. If it must be chosen
      and you don't know, ask.
   6. Take a screenshot, check everything matches the listing, then press the site's
      Post / Publish / List button (the user confirmed this item in step 2).
   7. When the new listing page opens, copy its address and run
      `uv run python -m app.queue posted <listing_id> "<url>"`.
      If it fails: `uv run python -m app.queue failed <listing_id> "<short reason>"`.
   8. Pause a little before the next item.

5. **Report**: what was posted (with links), what wasn't and why.

The same queue is shown to people and other AI browsers at http://localhost:8000/post
(fields, photos, Mark as posted, and a "Take these down first" section). Use the `app.queue` commands above instead of that page.

## Taking down sold items

1. `uv run python -m app.queue delists` (JSON: `listing_id`, `site_name`, `url`,
   `title`, `price`, `why`, `my_listings_url`). Empty → nothing to remove.
2. Show the list (item, site, why) and get the user's OK to delete them. This can
   be the same OK as the posting list: show both together.
3. For each one: open its `url` (or, if empty, `my_listings_url` and find the listing
   by title and price; if you can't tell which one it is, ask). Check it's the right
   listing, then delete it with the site's own Delete / Remove button and confirm
   the site's "are you sure". If the site offers "Mark as sold" instead, ask the user
   which they prefer the first time.
4. `uv run python -m app.queue removed <listing_id>`. If it fails:
   `uv run python -m app.queue remove-failed <listing_id> "<short reason>"`.
   Never mark it removed unless you saw it gone.

Same rules as posting: logins, captchas and blocks mean stop and tell the user.

## Site notes

- **Depop** (https://www.depop.com/products/create/): no title field; hashtags go at
  the end of the description (already added). Up to 8 photos (one file input takes
  them all). Typing into the Category search can garble: use the "Suggested" chips
  under it (e.g. "Men / Sweatshirts"). Depop auto-fills brand and colors from the
  description: remove colors that aren't in the listing. Size is letters only
  (XS-XXL): for EU/numbered sizes ask the user (Our Legacy 48 = M). Several saved
  "Shipping from" addresses: ask which the first time (use `ship_from` from the queue; if it's empty, ask and suggest they set SHIP_FROM in .env).
  Package size is pre-suggested. Cookie banner: choose "Essential only".
- **Grailed** (https://www.grailed.com/sell/new): Department / Category (e.g.
  Menswear > Tops), Sub-category, Designer (= brand, pick from the search list), Size
  ("US M / EU 48-50" style), Item Name (= title), Color, Condition, Description,
  Price (whole dollars), photos (up to 9; upload all to the first slot's file input).
  **Smart Pricing is ON by default** (auto price drops): ask; the user turned it off.
  Accept Offers on is fine. Grailed charges 6% instead of 9% under $120: mention it
  if the price is $120-ish. Ships from the saved address (`ship_from`), US only.
- **Facebook Marketplace** (https://www.facebook.com/marketplace/create/item): page 1:
  photos (up to 10), title, price, category (use the suggestion chips), condition,
  description, then "More details" (color, material...). "Next" goes to Delivery:
  location (`ship_from` from the queue; Facebook may default to another city) and
  delivery method. The user wants pickup + shipping, but **Facebook shipping needs the
  user to enter bank and SSN/tax info themselves** ("Set up shipping"). Never fill that
  in: press "Finish later". Until they've set it up, ask whether to post pickup-only
  or wait. Your listings: https://www.facebook.com/marketplace/you/selling
- If a site's form looks different from these notes, adapt to what's on screen and
  tell the user what changed, so these notes can be updated.
