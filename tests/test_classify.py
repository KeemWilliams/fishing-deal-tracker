"""fpt.core.classify: store product type and name to a gear category."""

from __future__ import annotations

import pytest

from fpt.core.classify import classify

CASES = [
    ("Shimano Curado 200 Casting Reel", "", "reel"),
    ("St. Croix Triumph Spinning Rod", "Spinning Rods", "rod"),
    ("Abu Garcia Max Pro Combo", "", "combo"),
    ("Ugly Stik GX2 Rod and Reel", "Spinning Rods", "combo"),
    ("Lew's Speed Spool", "Rod & Reel Combo's", "combo"),
    ("PowerPro Braided Line 150yd", "", "line"),
    ("Seaguar Fluorocarbon Leader", "", "line"),
    ("Zoom Trick Worm", "", "soft_bait"),
    ("Keitech Paddle Tail Swimbait", "", "soft_bait"),
    ("Phat Lab DSR Swimbaits", "Jointed Swimbaits", "hard_bait"),
    ("Strike King 6XD Crankbait with Mustad Hooks", "", "hard_bait"),
    ("Megabass Vision 110 Jerkbait", "", "hard_bait"),
    ("Hot Rod Spoon", "", "hard_bait"),
    ("Gamakatsu EWG Worm Hook", "", "terminal"),
    ("Owner Magnum Shaky Football Head 3pk", "Jig Head", "terminal"),
    ("Tungsten Drop Shot Weight", "", "terminal"),
    ("Frabill Landing Net", "", "net"),
    ('Net Bait 11" C-Mac', "Soft Baits", "soft_bait"),
    ("Garmin Striker Fish Finder", "", "electronics"),
    ("Minn Kota Endura Trolling Motor", "", "electronics"),
    ("Old Town Sportsman Kayak", "", "kayak"),
    ("Bending Branches Angler Kayak Paddle", "", "kayak"),
    ("Ugly Stik Kayak Spinning Rod", "", "rod"),
    ("Megabass Brush Snap Back Hat", "Hats", "apparel"),
    ("Huk Performance Hoodie", "", "apparel"),
    ("Rapala Rain Jacket Gray/Red", "Apparel", "apparel"),
    ("Bajio Bales Beach Sunglasses", "Sunglasses", "apparel"),
    ("Fish Hook T-Shirt", "Accessories", "apparel"),
    ("Gator Waders Swamp Jacket", "Apparel", "apparel"),
    ("Simms G3 Guide Stockingfoot Wader", "Chest Waders", "waders"),
    ("Miss Mayfly MOXIE Wading Pant", "Wading Pants", "other"),
    ("Simms Freestone Wading Boots", "", "waders"),
    ("Onyx Fishing Life Jacket", "", "other"),
    ("Fish Monkey Casting Gloves", "", "other"),
    ("Simms Rod Sock", "", "other"),
    ("Scotty Kayak Rod Holder", "", "other"),
    ("Rapala Touch Screen Scale 15lb", "Terminal Tackle", "tools"),
    ("Echo Ion Spare Spool", "Fly Reels", "other"),
    ("Rapala Scissors", "Accessories", "tools"),
    ("Plano 3600 Tackle Box", "", "tackle_storage"),
    ("Tackle box", "", "tackle_storage"),
    ("Spiderwire Sling Tackle Bag", "Bags", "tackle_storage"),
    ("Flambeau Utility Box", "Terminal Tackle", "tackle_storage"),
    ("Lure Binder", "Accessories", "tackle_storage"),
    ("KastKing Tackle Backpack", "", "tackle_storage"),
    ("Plano Stowaway Organizer Tray", "Tackle Storage", "tackle_storage"),
    ("Fishing pliers", "", "tools"),
    ("Braid Line Cutter", "Line", "tools"),
    ("Boga Lip Gripper", "", "tools"),
    ("Fish Grip", "", "tools"),
    ("Dr. Slick Hook Remover", "", "tools"),
    ("ARC Dehooker", "", "tools"),
    ("Hook Sharpener", "Terminal Tackle", "tools"),
    ("Double Barrel Crimpers", "", "tools"),
    ("Nail Knot Tool", "Accessories", "tools"),
    ("Digital Fishing Scale", "Pliers & Tools", "tools"),
    ("Chest waders", "", "waders"),
    ("Frogg Toggs Hip Boots", "Boots", "waders"),
    ("Korkers Wading Shoes", "Footwear", "waders"),
    ("Simms Freestone Boot", "Wading Boots", "waders"),
    ("Chest Waders - Frog Camo", "", "waders"),
    ("Simms Waist Wader Pant", "", "waders"),
    ("Chest Waders + Belt", "Waders", "waders"),
    ("Guide Waders with Wading Belt", "", "waders"),
    ("Simms Wading Belt", "Waders", "other"),
    ("Wader Repair Kit", "Wader Accessories", "other"),
    ("Wader Hanger", "", "other"),
    ("Simms Guide Wading Jacket", "Waders", "apparel"),
    ("Simms Wader Socks", "", "apparel"),
    ("Xtratuf Deck Boots", "", "other"),
    ("Plano Rod Case", "", "other"),
    ("Monthly Mystery Box", "", "other"),
    ("Perch Color Fish Scale Swimbait", "", "soft_bait"),
]


@pytest.mark.parametrize("name, product_type, expected", CASES)
def test_classify(name, product_type, expected):
    assert classify(name, product_type) == expected


@pytest.mark.parametrize("name", ["Megabass Mag Draft", "PowerPro", "", None])
def test_unrecognised_is_none_not_a_guess(name):
    assert classify(name) is None
