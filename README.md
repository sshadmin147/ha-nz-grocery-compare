# NZ Grocery Compare

**Size-aware supermarket price comparison for Home Assistant: PAK'nSAVE, New World and Woolworths.**

Build your grocery list in the card, and this integration prices it at each store, tells
you which is cheapest, and fills each store's online trolley. The list belongs to the
integration: it isn't Home Assistant's shopping list or any other to-do list.
It's a fork of [Basket Brain](https://github.com/letitbe-dull/basket-brain) by
@letitbe-dull, with the matching rebuilt so that it compares like for like.

## What's different from Basket Brain

| | Basket Brain | NZ Grocery Compare |
|---|---|---|
| "bacon 800g" | Cheapest bacon wins, even a 350g pack | Closest size to 800g wins, then lowest price per kg |
| "chicken drumsticks 1.7kg" | Priced as 1 kg | $/kg × 1.7 kg |
| Product names | Shortened ("Spread") | Brand + name + size ("Vegemite Spread 220g") |
| Checking a match | Not possible | Every match links to the store's product page, with its size and price per kg/L/item |
| Wrong match | Pin a product ID by hand | Tap **Change product** and pick from the closest-sized options at each store |
| Quantities | Whole numbers | Fractions allowed for per-kg lines |
| Card | 3D flip (broken on iPad/iPhone Safari) | Flat card with tabs: List, Specials, Cart |
| "Cheapest" store | Can win by missing items | Stores that found every item are preferred |

## Tips for your list

- **Add the size you want**: `middle bacon 800g`, `milk 2L`, `eggs 12pk`. The size is
  used to pick the right pack, and it's left out of the store search.
- **For loose meat and produce, add the weight**: `chicken drumsticks 1.7kg`. Per-kg
  products are priced at that weight. For loose produce you'd rather count (potatoes,
  onions), switch the item to **Each** and set how many; the price is an estimate from
  the weight per item (≈200 g unless you change it), as the store charges the real weight.
- **Club Deals and specials** are applied automatically and tagged on the card.
- Keep names general where you can (`garlic broccoli` beats a full product title from
  one store); then use **Change product** to lock the exact one.

## Installation

Requires Home Assistant OS or Supervised (for the login add-on).

1. **Login add-on**: this uses Basket Brain's **Basket Brain Login** add-on, which
   handles the supermarket sign-ins. If you don't have it, add the repository
   `https://github.com/letitbe-dull/basket-brain` under **Settings → Apps → App store →
   ⋮ → Repositories**, then install and start **Basket Brain Login**. If Basket Brain is
   already set up, the add-on is shared and nothing needs changing.
2. **Integration**: in **Settings → Marketplace → ⋮ → Add from link**, add
   `https://github.com/sshadmin147/ha-nz-grocery-compare` as an **Integration**,
   install **NZ Grocery Compare** and restart Home Assistant.
3. **Set it up**: **Settings → Devices & services → Add integration → NZ Grocery Compare**.
   Enter your Woolworths and/or Foodstuffs (PAK'nSAVE/New World) logins and pick your stores.

It can run alongside Basket Brain while you compare them; its entities are named
`sensor.grocery_compare_*`. The first time it starts, it copies any items on Home
Assistant's shopping list into its own list once; after that the shopping list isn't
read or changed.

## The card

```yaml
type: custom:nz-grocery-card
title: Groceries   # optional
min_height: 600    # optional
```

The card registers itself; refresh the browser (or reset the frontend cache in the
Companion app) after installing.

- **List**: search for products and add the exact one (PAK'nSAVE and New World prices
  side by side, closest size first), or add your text as typed; see each store's match with size, price per kg and a link,
  change quantities, tick items off or remove them, and **Change product** to pick from the shortlist.
  🔒 = you chose this product. ⚠ = unsure match. *≠ size* = no pack near your size.
  Adding a product from search locks it only at the stores where it came up; other
  stores are marked "not buying here" instead of guessing. ✕ on any store line does the
  same; **Undo** brings the store back.
- **Specials**: things you buy often that are on special.
- **Cart**: split the shop. Every item starts at its cheapest store; move items between
  stores with one tap, untick anything you don't want sent, see what the split saves over a single shop, then press
  **Add N to PAK'nSAVE trolley** (and the same for the other store). It only fills each
  online trolley — you check out on each store's site.

  **If things are already in your trolley:** the card reads each trolley first (and shows
  "in trolley ×2" per item, plus anything else in there). Sending *tops up* to your list
  amount: an item already there at or above it is left alone, a lower amount is raised,
  nothing is ever lowered or added twice, and trolley items that aren't on your list are
  never touched. If a trolley can't be read, nothing is sent. Loose per-kg items go in by
  weight where the store accepts it, otherwise as whole units (rounded up) and the card
  says so; Woolworths per-kg items have to be added by hand.

## Services

| Service | What it does |
|---|---|
| `nz_grocery_compare.add_item` / `remove_item` / `clear_list` | Edit the grocery list (adding an item that's already there adds one more) |
| `nz_grocery_compare.set_buy_mode` | Buy a loose product by count ("each") or by weight |
| `nz_grocery_compare.search_products` | Search every store and return products, closest size first (returns a response) |
| `nz_grocery_compare.add_product` | Add a specific product to the list, already locked in |
| `nz_grocery_compare.find_options` | Search every store for an item and return the closest-sized options (returns a response) |
| `nz_grocery_compare.select_product` | Lock an item to a product at a store (PAK'nSAVE/New World picks carry across) |
| `nz_grocery_compare.clear_selection` | Unlock an item so it's matched automatically again |
| `nz_grocery_compare.assign_store` | Send an item to a particular store's trolley (empty = cheapest) |
| `nz_grocery_compare.add_to_trolley` | Top up a store's online trolley to your list amounts for its items (returns what was added / already there) |
| `nz_grocery_compare.set_store_availability` | Mark an item as not bought at a store (or allow it again) |
| `nz_grocery_compare.check_trolleys` | Read what's in each store's online trolley |
| `nz_grocery_compare.set_quantity` | How many (or how many kg) to buy |
| `nz_grocery_compare.build_cheapest_cart` / `build_cart` / `approve_cart` | Stage and approve an online trolley |
| `nz_grocery_compare.relogin` | Force a fresh supermarket sign-in |
| `nz_grocery_compare.pin_alias`, `approve_resolution`, `rebuild_map`, `schedule_build` | As in Basket Brain |

## Credits and licence

Based on [Basket Brain](https://github.com/letitbe-dull/basket-brain) © letitbe-dull, MIT
licence. This fork keeps the MIT licence; see [LICENSE](LICENSE).

Not affiliated with or endorsed by Woolworths NZ or Foodstuffs. It automates your own
account under their terms; use at your own risk.
