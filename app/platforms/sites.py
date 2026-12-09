"""Sites that Claude posts to (and removes from) for you through Claude in Chrome (no API for them).

Each entry is what Claude needs to know about a site's sell form. The posting
steps themselves live in the "post-listings" skill: .claude/skills/post-listings/SKILL.md
"""
SITES = {
    "depop": {
        "name": "Depop",
        "sell_url": "https://www.depop.com/products/create/",
        # Where to find your own listings if a listing has no saved link (go to your shop from the profile icon)
        "my_listings_url": "https://www.depop.com/",
        "max_photos": 8,  # Depop allows 8 (checked 2026-12-08)
        "hashtags_in_description": True,  # Depop has no title; hashtags go at the end of the description
        "whole_dollars": False,
        "conditions": {
            "New with tags": "Brand new",
            "New without tags": "Like new",
            "Excellent": "Used - Excellent",
            "Good": "Used - Good",
            "Fair": "Used - Fair",
            "Poor": "Used - Fair",
        },
    },
    "grailed": {
        "name": "Grailed",
        "sell_url": "https://www.grailed.com/sell/new",
        "my_listings_url": "https://www.grailed.com/users/myitems",
        "max_photos": 8,
        "hashtags_in_description": False,
        "whole_dollars": True,  # Grailed prices are whole dollars
        "conditions": {
            "New with tags": "New/Never Worn",
            "New without tags": "New/Never Worn",
            "Excellent": "Gently Used",
            "Good": "Used",
            "Fair": "Used",
            "Poor": "Very Worn",
        },
    },
    "facebook": {
        "name": "Facebook Marketplace",
        "sell_url": "https://www.facebook.com/marketplace/create/item",
        "my_listings_url": "https://www.facebook.com/marketplace/you/selling",
        "max_photos": 10,
        "hashtags_in_description": False,  # Facebook has its own "product tags" box instead
        "whole_dollars": True,
        "conditions": {
            "New with tags": "New",
            "New without tags": "Used - Like New",
            "Excellent": "Used - Like New",
            "Good": "Used - Good",
            "Fair": "Used - Fair",
            "Poor": "Used - Fair",
        },
    },
}
