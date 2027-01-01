"""The 30 products migration 026 moves, with the store's title and page."""

from typing import NamedTuple


class Target(NamedTuple):
    slug: str
    wrong: str
    right: str
    title: str
    url: str


TARGETS = (
    Target(
        '300g-10-1-2oz-zebra-glow-butterfly-flat-fall',
        'other', 'hard_bait',
        'BUTTERFLY FLAT FALL',
        'https://fishshop.shimano.com/products/butterfly-flat-fall',
    ),
    Target(
        'tzbfcc66ma-terez-bw-bfc-cast',
        'other', 'rod',
        'TEREZ BW BFC CAST',
        'https://fishshop.shimano.com/products/terez-bw-bfc-cast',
    ),
    Target(
        'tzbw48mhfruba-terez-bw-full-roller-uni-butt',
        'other', 'rod',
        'TEREZ BW FULL ROLLER UNI BUTT',
        'https://fishshop.shimano.com/products/terez-bw-full-roller-uni-butt',
    ),
    Target(
        'blast-bone-jr-blast-bone-jr',
        'other', 'hard_bait',
        'BLAST BONE JR',
        'https://fishshop.shimano.com/products/blast-bone-jr',
    ),
    Target(
        'drift-fry-4-0-drift-fry-4-0',
        'other', 'hard_bait',
        'DRIFT FRY 4.0',
        'https://fishshop.shimano.com/products/drift-fry-4',
    ),
    Target(
        'drift-fry-5-2-drift-fry-5-2',
        'other', 'hard_bait',
        'DRIFT FRY 5.2',
        'https://fishshop.shimano.com/products/drift-fry',
    ),
    Target(
        'dunkle-dunkle',
        'other', 'hard_bait',
        'DUNKLE',
        'https://fishshop.shimano.com/products/dunkle',
    ),
    Target(
        'mc-60-sr-mc-60-sr',
        'other', 'hard_bait',
        'MC 60 SR',
        'https://fishshop.shimano.com/products/mc-60-sr',
    ),
    Target(
        'spro-kgb-chad-shad-180-spro-kgb-chad-shad-180',
        'other', 'hard_bait',
        'SPRO KGB Chad Shad 180',
        'https://www.sportsmans.com/fishing-gear-supplies/lures-bait/hard-baits/spro-kgb-chad-shad-180/p/p292547',
    ),
    Target(
        'savage-gear-sucker-prop-musky-bait-10in-savage-gear-sucker-prop-musky-bait-10in',
        'other', 'hard_bait',
        'Savage Gear Sucker Prop Musky Bait - 10in',
        'https://www.sportsmans.com/fishing-gear-supplies/lures-bait/hard-baits/savage-gear-sucker-prop-musky-bait-10in/p/p322137',
    ),
    Target(
        'scientific-anglers-amplitude-trout-taper-scientific-anglers-amplitude-trout-taper',
        'other', 'line',
        'Scientific Anglers Amplitude Trout Taper',
        'https://www.sportsmans.com/fishing-gear-supplies/fly-fishing/fly-line/scientific-anglers-amplitude-trout-taper/p/p57091',
    ),
    Target(
        'hi-vis-yellow-150-yards-40-lb-power-pro-braided-line',
        'other', 'line',
        'Power Pro Braided Line',
        'https://rodlocker.com/products/power-pro-braided-line',
    ),
    Target(
        'trojan-12-volt-marine-rv-deep-cycle-flooded-battery-wet-lead-acid-battery-trojan-12-volt-marine-rv-deep-cycle-flooded-battery-wet-lead-acid-battery',
        'other', 'electronics',
        'Trojan 12 Volt Marine/RV Deep-Cycle Flooded Battery/Wet Lead-Acid Battery',
        'https://www.sportsmans.com/boats-kayaks-canoes-boating-supplies/boat-equipment/marine-electronics-accessories/trojan-12-volt-marinerv-deep-cycle-flooded-batterywet-lead-acid-battery/p/409425',
    ),
    Target(
        'trojan-motive-scs200-battery-trojan-motive-scs200-battery',
        'other', 'electronics',
        'Trojan Motive SCS200 Battery',
        'https://www.sportsmans.com/boats-kayaks-canoes-boating-supplies/boat-equipment/electric-motor-accessories/trojan-motive-scs200-battery/p/409426',
    ),
    Target(
        'trojan-motive-scs225-battery-trojan-motive-scs225-battery',
        'other', 'electronics',
        'Trojan Motive SCS225 Battery',
        'https://www.sportsmans.com/boats-kayaks-canoes-boating-supplies/boat-equipment/electric-motor-accessories/trojan-motive-scs225-battery/p/409427',
    ),
    Target(
        'eskimo-e40-electric-ice-fishing-auger-battery-eskimo-e40-electric-ice-fishing-auger-battery',
        'other', 'electronics',
        'Eskimo E40 Electric Ice Fishing Auger Battery',
        'https://www.sportsmans.com/fishing-gear-supplies/ice-fishing/ice-augers-accessories/eskimo-e40-electric-ice-fishing-auger-battery-40v-40ah/p/1816464',
    ),
    Target(
        'humminbird-pc-10-power-cable-humminbird-pc-10-power-cable',
        'other', 'electronics',
        'Humminbird PC 10 Power Cable',
        'https://www.sportsmans.com/boats-kayaks-canoes-boating-supplies/boat-equipment/marine-electronics-accessories/humminbird-pc-10-power-cable/p/1306696',
    ),
    Target(
        'marcum-universal-sla-charger-with-sae-plug-marine-electronic-accessory-marcum-universal-sla-charger-with-sae-plug-marine-electronic-accessory',
        'other', 'electronics',
        'Marcum Universal SLA Charger With SAE Plug Marine Electronic Accessory',
        'https://www.sportsmans.com/boats-kayaks-canoes-boating-supplies/boat-equipment/marine-electronics-accessories/marcum-universal-sla-charger-with-sae-plug-marine-electronic-accessory/p/1694227',
    ),
    Target(
        'minn-kota-on-board-precision-charger-minn-kota-on-board-precision-charger',
        'other', 'electronics',
        'Minn Kota On-Board Precision Charger',
        'https://www.sportsmansguide.com/product/index/minn-kota-on-board-precision-charger?a=3019568',
    ),
    Target(
        'norsk-lithium-ion-battery-charger-w-quick-connect-harness-norsk-lithium-ion-battery-charger-w-quick-connect-harness',
        'other', 'electronics',
        'Norsk Lithium-Ion Battery Charger w/ Quick Connect Harness',
        'https://www.sportsmans.com/boats-kayaks-canoes-boating-supplies/boat-equipment/electric-motor-accessories/norsk-lithium-ion-battery-charger-w-quick-connect-harness/p/1652358',
    ),
    Target(
        'lew-s-mach-hatchpack-lew-s-mach-hatchpack',
        'other', 'tackle_storage',
        "Lew's MACH HatchPack",
        'https://www.sportsmans.com/fishing-gear-supplies/tackle-storage/soft-tackle-boxes/lews-mach-hatchpack/p/1637769',
    ),
    Target(
        'lost-creek-teardrop-float-tube-lost-creek-teardrop-float-tube',
        'soft_bait', 'other',
        'Lost Creek Teardrop Float Tube',
        'https://www.sportsmans.com/boats-kayaks-canoes-boating-supplies/watercraft/float-tubes-pontoons/lost-creek-teardrop-float-tube-blue/p/1751809',
    ),
    Target(
        'bubba-hook-extractor-12in-bubba-hook-extractor-12in',
        'terminal', 'tools',
        'Bubba Hook Extractor - 12in',
        'https://www.sportsmans.com/fishing-gear-supplies/fishing-accessories/hook-keepers/removers/bubba-hook-extractor-12in/p/1626630',
    ),
    Target(
        'lost-creek-soft-grip-hook-file-and-forcep-lost-creek-soft-grip-hook-file-and-forcep',
        'terminal', 'tools',
        'Lost Creek Soft Grip Hook File and Forcep',
        'https://www.sportsmans.com/fishing-gear-supplies/fly-fishing/fly-fishing-tools/accessories/lost-creek-soft-grip-hook-file-and-forcep-blue/p/1819166',
    ),
    Target(
        'p-line-fishing-tool-combo-kit-8pc-p-line-fishing-tool-combo-kit-8pc',
        'combo', 'tools',
        'P-Line Fishing Tool Combo Kit - 8pc',
        'https://www.sportsmans.com/fishing-gear-supplies/fishing-accessories/pliers-multi-tools/p-line-fishing-tool-combo-kit-8pc/p/1525740',
    ),
    Target(
        'cold-snap-maki-plastic-craigi-xl-ice-fishing-lure-cold-snap-maki-plastic-craigi-xl-ice-fishing-lure',
        'terminal', 'soft_bait',
        'Cold Snap Maki Plastic Craigi XL Ice Fishing Lure',
        'https://www.sportsmans.com/fishing-gear-supplies/lures-bait/soft-baits/cold-snap-maki-plastic-craigi-xl-ice-fishing-lure/p/p232912',
    ),
    Target(
        'evergreen-last-ace-140-line-thru-evergreen-last-ace-140-line-thru',
        'line', 'soft_bait',
        'Evergreen Last Ace 140 (Line-Thru)',
        'https://www.thornebros.com/products/evergreen-last-ace-140-line-thru',
    ),
    Target(
        'berkley-haul-of-fame-bass-bait-box-kit-assorted-39-piece-berkley-haul-of-fame-bass-bait-box-kit-assorted-39-piece',
        'tackle_storage', 'soft_bait',
        'Berkley Haul Of Fame Bass Bait Box Kit - Assorted, 39 Piece',
        'https://www.sportsmans.com/fishing-gear-supplies/lures-bait/soft-baits/berkley-haul-of-fame-bass-bait-box-kit-assorted-39-piece/p/1946916',
    ),
    Target(
        'berkley-haul-of-fame-saltwater-bait-box-kit-assorted-42-piece-berkley-haul-of-fame-saltwater-bait-box-kit-assorted-42-piece',
        'tackle_storage', 'soft_bait',
        'Berkley Haul Of Fame Saltwater Bait Box Kit - Assorted, 42 Piece',
        'https://www.sportsmans.com/fishing-gear-supplies/lures-bait/soft-baits/berkley-haul-of-fame-saltwater-bait-box-kit-assorted-42-piece/p/1946919',
    ),
    Target(
        'berkley-haul-of-fame-walleye-bait-box-kit-assorted-56-piece-berkley-haul-of-fame-walleye-bait-box-kit-assorted-56-piece',
        'tackle_storage', 'hard_bait',
        'Berkley Haul Of Fame Walleye Bait Box Kit - Assorted, 56 Piece',
        'https://www.sportsmans.com/fishing-gear-supplies/lures-bait/hard-baits/berkley-haul-of-fame-walleye-bait-box-kit-assorted-56-piece/p/1946917',
    ),
)
