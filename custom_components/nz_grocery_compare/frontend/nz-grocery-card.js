/**
 * NZ Grocery Compare card.
 *
 * One flat card (no 3D flip, so nothing for iOS Safari to get wrong) with
 * three tabs:
 *   List     — add items, per-item matches at each store with size, unit
 *              price, line total and a link; "Change" opens a size-ranked
 *              shortlist to lock the right product.
 *   Specials — things you usually buy that are on special.
 *   Cart     — build the cheapest cart and approve it.
 *
 * Entities are discovered from the entity registry (platform
 * `nz_grocery_compare`), so the card needs no config.
 */

const DOMAIN = "nz_grocery_compare";
const CHAINS = ["paknsave", "newworld", "woolworths"];
const CHAIN_INFO = {
  paknsave: { name: "PAK'nSAVE", short: "PS", color: "#FFD100", ink: "#1a1a1a" },
  newworld: { name: "New World", short: "NW", color: "#E11B22", ink: "#ffffff" },
  woolworths: { name: "Woolworths", short: "WW", color: "#00A651", ink: "#ffffff" },
};
const DEFAULT_MIN_HEIGHT = 420;

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
const money = (n) =>
  typeof n === "number" && Number.isFinite(n) ? `$${n.toFixed(2)}` : "—";
const unitPrice = (o) =>
  o && typeof o.unit_price === "number" ? `$${o.unit_price.toFixed(2)}/${o.unit}` : "";
const dealTag = (deal, was) =>
  `<span class="tag deal" title="${deal === "club" ? "Club Deal" : "Special"}${typeof was === "number" ? ` — was $${was.toFixed(2)}` : ""}">${deal === "club" ? "Club" : "Special"}${typeof was === "number" ? ` <s>$${was.toFixed(2)}</s>` : ""}</span>`;
const qtyLabel = (q) => (Number.isInteger(q) ? `${q}` : `${Number(q).toFixed(1)}`);

const STYLES = `
  :host { display: block; }
  ha-card { overflow: hidden; display: flex; flex-direction: column; }
  .head { display: flex; align-items: center; gap: 8px; padding: 14px 16px 6px; }
  .title { font-weight: 600; font-size: 16px; flex: 1; }
  .warn { color: var(--warning-color, #f4b400); font-size: 12px; }

  .totals { display: grid; gap: 8px; padding: 6px 16px 12px;
    grid-template-columns: repeat(var(--n, 2), minmax(0, 1fr)); }
  .tot { border-radius: 12px; padding: 10px 12px;
    background: var(--secondary-background-color, rgba(127,127,127,.12));
    border: 1px solid transparent; position: relative; }
  .tot.best { border-color: var(--success-color, #43a047); }
  .tot .store { font-size: 12px; font-weight: 600; display: flex; gap: 6px; align-items: center; }
  .tot .amt { font-size: 24px; font-weight: 600; font-variant-numeric: tabular-nums; margin-top: 2px; }
  .tot .sub { font-size: 11px; color: var(--secondary-text-color); }
  .dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
  .badge { font-size: 10px; font-weight: 700; border-radius: 6px; padding: 2px 6px; }

  .tabs { display: flex; border-bottom: 1px solid var(--divider-color); padding: 0 8px; }
  .tab { flex: 1; text-align: center; padding: 10px 4px; cursor: pointer; font-size: 13px;
    font-weight: 600; color: var(--secondary-text-color); border-bottom: 2px solid transparent;
    background: none; border-top: 0; border-left: 0; border-right: 0; font-family: inherit; }
  .tab.on { color: var(--primary-color); border-bottom-color: var(--primary-color); }

  .body { overflow-y: auto; flex: 1; }
  .add { display: flex; gap: 8px; padding: 12px 16px; }
  .add input { flex: 1; min-width: 0; font: inherit; color: var(--primary-text-color);
    background: var(--secondary-background-color, rgba(127,127,127,.12));
    border: 1px solid var(--divider-color); border-radius: 10px; padding: 9px 12px; }
  button.btn { font: 600 13px/1 inherit; font-family: inherit; border-radius: 10px; border: 0;
    padding: 9px 14px; cursor: pointer; background: var(--primary-color);
    color: var(--text-primary-color, #fff); }
  button.btn.ghost { background: none; color: var(--primary-color);
    border: 1px solid var(--divider-color); }
  button.btn.small { padding: 6px 10px; font-size: 12px; }
  button.btn:disabled { opacity: .5; cursor: default; }

  .item { padding: 10px 16px 12px; border-top: 1px solid var(--divider-color); }
  .item-head { display: flex; align-items: center; gap: 8px; }
  .item-name { font-weight: 600; flex: 1; min-width: 0; }
  .req { font-size: 11px; color: var(--secondary-text-color); font-weight: 500; margin-left: 4px; }
  .qty { display: flex; align-items: center; gap: 4px; font-variant-numeric: tabular-nums; font-size: 13px; }
  .qty button, .icon { width: 26px; height: 26px; border-radius: 8px; border: 1px solid var(--divider-color);
    background: none; color: var(--primary-text-color); cursor: pointer; font: inherit; line-height: 1;
    display: inline-flex; align-items: center; justify-content: center; padding: 0; }

  .row { display: grid; grid-template-columns: 30px minmax(0, 1fr) auto; gap: 8px;
    align-items: center; margin-top: 8px; }
  .row .pname { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .row .pname a { color: var(--primary-text-color); text-decoration: none;
    border-bottom: 1px dotted var(--secondary-text-color); }
  .row .meta { font-size: 11px; color: var(--secondary-text-color); white-space: nowrap;
    overflow: hidden; text-overflow: ellipsis; }
  .row .price { text-align: right; font-variant-numeric: tabular-nums; font-size: 14px; font-weight: 600; }
  .row .price.best { color: var(--success-color, #43a047); }
  .row .price small { display: block; font-size: 11px; font-weight: 400; color: var(--secondary-text-color); }
  .flag { color: var(--warning-color, #f4b400); }
  .missing { font-size: 12px; color: var(--secondary-text-color); }
  .missing a { color: var(--primary-color); }
  .actions { display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }

  .picker { margin-top: 10px; border-radius: 12px; padding: 8px 10px;
    background: var(--secondary-background-color, rgba(127,127,127,.12)); }
  .picker h4 { margin: 6px 0; font-size: 12px; display: flex; align-items: center; gap: 6px; }
  .opt { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; gap: 8px; align-items: center;
    padding: 6px 0; border-top: 1px solid var(--divider-color); font-size: 13px; }
  .opt:first-of-type { border-top: 0; }
  .opt a { color: var(--primary-text-color); }
  .opt .p { text-align: right; font-variant-numeric: tabular-nums; }
  .opt .p small { display: block; font-size: 11px; color: var(--secondary-text-color); }
  .opt.cur { font-weight: 600; }
  .tag { font-size: 10px; border-radius: 6px; padding: 1px 5px; margin-left: 4px;
    background: var(--divider-color); color: var(--primary-text-color); font-weight: 600; }
  .tag.exact { background: var(--success-color, #43a047); color: #fff; }
  .tag.deal { background: #7c3aed; color: #fff; }
  .tag.deal s { opacity: .75; font-weight: 400; }
  .tag.different { background: var(--warning-color, #f4b400); color: #1a1a1a; }

  .results { margin: 0 16px 12px; border-radius: 12px; overflow: hidden;
    background: var(--secondary-background-color, rgba(127,127,127,.12)); }
  .results .rhead { display: flex; align-items: center; gap: 8px; padding: 8px 12px;
    font-size: 12px; color: var(--secondary-text-color); }
  .res { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; gap: 10px;
    align-items: center; padding: 9px 12px; border-top: 1px solid var(--divider-color); }
  .res .rn { font-size: 13px; }
  .res .rn a { color: var(--primary-text-color); text-decoration: none; }
  .res .rm { font-size: 11px; color: var(--secondary-text-color); margin-top: 2px; }
  .res .rp { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; }
  .chip { font-size: 12px; border-radius: 8px; padding: 3px 6px; white-space: nowrap;
    font-variant-numeric: tabular-nums; border: 1px solid var(--divider-color); }
  .chip.low { border-color: var(--success-color, #43a047); color: var(--success-color, #43a047); font-weight: 600; }
  .empty { padding: 24px 16px; text-align: center; color: var(--secondary-text-color); }
  .special { display: flex; gap: 10px; align-items: center; padding: 10px 16px;
    border-top: 1px solid var(--divider-color); font-size: 13px; }
  .special .n { flex: 1; min-width: 0; }
  .special s { color: var(--secondary-text-color); }
  .cart { padding: 14px 16px; display: grid; gap: 10px; }
  .cart ul { margin: 0; padding-left: 18px; font-size: 13px; }
  .note { font-size: 12px; color: var(--secondary-text-color); }
`;

class NzGroceryCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._tab = "list";
    this._open = null; // phrase whose picker is open
    this._loading = null; // phrase whose options are loading
    this._busy = false;
    this._sig = "";
    this._query = "";
    this._results = null; // {chain: [option]} from search_products
    this._searching = false;
    this._added = new Set();
    this._pending = []; // items just added, shown until the list catches up
    this._skip = new Set(); // "chain|phrase" left out of the next trolley send
  }

  setConfig(config) {
    this._config = { min_height: DEFAULT_MIN_HEIGHT, ...(config || {}) };
    this._sig = "";
    if (this._hass) this._render();
  }

  set hass(hass) {
    this._hass = hass;
    const sig = this._signature();
    if (sig !== this._sig) {
      this._sig = sig;
      this._render();
    }
  }

  getCardSize() {
    return 8;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  static getStubConfig() {
    return {};
  }

  // ---------------------------------------------------------------- entities

  _ids() {
    const h = this._hass;
    if (!h?.entities) return {};
    const ids = { totals: {}, login: {} };
    for (const [id, e] of Object.entries(h.entities)) {
      if (e.platform !== DOMAIN) continue;
      const k = e.translation_key || id.split(".")[1];
      const chain = CHAINS.find((c) => k.endsWith(c) || k.endsWith(c.replace("paknsave", "pak_nsave")));
      if (id.startsWith("binary_sensor.") && chain) ids.login[chain] = id;
      else if (k.includes("basket_total") && chain) ids.totals[chain] = id;
      else if (k.includes("shopping_list")) ids.list = id;
      else if (k.includes("pending_cart")) ids.cart = id;
      else if (k.includes("specials")) ids.specials = id;
    }
    return ids;
  }

  _signature() {
    const h = this._hass;
    if (!h) return "";
    const ids = this._ids();
    const watch = [ids.list, ids.cart, ids.specials,
      ...Object.values(ids.totals), ...Object.values(ids.login)];
    return watch.map((id) => (id && h.states[id] ? h.states[id].last_updated : "")).join("|");
  }

  _attr(id, key) {
    return id ? this._hass.states[id]?.attributes?.[key] : undefined;
  }

  _chains(ids) {
    const fromList = this._attr(ids.list, "chains");
    if (Array.isArray(fromList) && fromList.length) {
      return CHAINS.filter((c) => fromList.includes(c));
    }
    const live = CHAINS.filter((c) => ids.totals[c]);
    return live.length ? live : ["paknsave", "newworld"];
  }

  // ----------------------------------------------------------------- render

  _render() {
    if (!this._hass || !this._config) return;
    const ids = this._ids();
    const chains = this._chains(ids);
    const items = this._attr(ids.list, "items") || [];
    const totals = this._attr(ids.list, "totals") || {};
    const degraded = this._attr(ids.list, "degraded_chains") || [];
    const signedOut = chains.filter((c) => this._hass.states[ids.login[c]]?.state === "off");

    // Keep the add box's text across re-renders.
    const draft = this.shadowRoot.querySelector("#add")?.value || "";
    const scroll = this.shadowRoot.querySelector(".body")?.scrollTop || 0;

    let body = "";
    if (!ids.list) {
      body = `<div class="empty">NZ Grocery Compare isn't set up yet — add the integration
        under Settings → Devices &amp; services.</div>`;
    } else if (this._tab === "list") {
      body = this._list(items, chains);
    } else if (this._tab === "specials") {
      body = this._specials(ids);
    } else {
      body = this._cart(ids, chains, totals, items);
    }

    const specialsCount = Number(this._hass.states[ids.specials]?.state) || 0;
    this.shadowRoot.innerHTML = `
      <style>${STYLES}</style>
      <ha-card style="min-height:${Number(this._config.min_height) || DEFAULT_MIN_HEIGHT}px">
        <div class="head">
          <span class="title">${esc(this._config.title || "Groceries")}</span>
          ${signedOut.length ? `<span class="warn">⚠ ${signedOut.map((c) => CHAIN_INFO[c].name).join(", ")} signed out</span>` : ""}
          ${degraded.length ? `<span class="warn">⚠ ${degraded.map((c) => CHAIN_INFO[c]?.name || c).join(", ")} not responding</span>` : ""}
        </div>
        ${this._totals(chains, totals, items)}
        <div class="tabs">
          <button class="tab ${this._tab === "list" ? "on" : ""}" data-tab="list">List · ${items.length}</button>
          <button class="tab ${this._tab === "specials" ? "on" : ""}" data-tab="specials">Specials${specialsCount ? ` · ${specialsCount}` : ""}</button>
          <button class="tab ${this._tab === "cart" ? "on" : ""}" data-tab="cart">Cart</button>
        </div>
        <div class="body">${body}</div>
      </ha-card>`;

    const add = this.shadowRoot.querySelector("#add");
    if (add) add.value = draft;
    const b = this.shadowRoot.querySelector(".body");
    if (b) b.scrollTop = scroll;
    this._wire();
  }

  /** Cheapest store — preferring stores that found every item, so a store
   * isn't "cheapest" just because it's missing the expensive things. */
  _best(chains, totals, items = []) {
    const priced = chains.filter((c) => typeof totals[c] === "number" && totals[c] > 0);
    if (priced.length < 2) return null;
    const complete = priced.filter((c) => items.every((i) => i.stores?.[c]?.found));
    const pool = complete.length ? complete : priced;
    return pool.reduce((a, b) => (totals[a] <= totals[b] ? a : b));
  }

  _totals(chains, totals, items) {
    const best = this._best(chains, totals, items);
    const cells = chains.map((c) => {
      const info = CHAIN_INFO[c];
      const found = items.filter((i) => i.stores?.[c]?.found).length;
      const missing = items.length - found;
      return `<div class="tot ${c === best ? "best" : ""}">
        <div class="store"><span class="dot" style="background:${info.color}"></span>${info.name}
          ${c === best ? `<span class="badge" style="background:var(--success-color,#43a047);color:#fff">CHEAPEST</span>` : ""}</div>
        <div class="amt">${money(totals[c])}</div>
        <div class="sub">${missing > 0 ? `${missing} item${missing === 1 ? "" : "s"} not found` : items.length ? "every item found" : "&nbsp;"}</div>
      </div>`;
    });
    return `<div class="totals" style="--n:${chains.length}">${cells.join("")}</div>`;
  }

  _list(items, chains) {
    const add = `<div class="add">
        <input id="add" placeholder="Search products, e.g. middle bacon 800g" enterkeyhint="search">
        <button class="btn" data-act="find">Search</button>
      </div>${this._resultsPanel(chains)}`;
    if (!items.length && !this._pending.length) {
      return add + `<div class="empty">The list is empty. Add a size to an item
        (800g, 2L, 12pk) and it'll match that size at each store.</div>`;
    }
    const have = new Set(items.map((i) => i.item.toLowerCase()));
    this._pending = this._pending.filter((p) => !have.has(p.toLowerCase()));
    const pending = this._pending.map((p) => `<div class="item"><div class="item-head">
        <div class="item-name">${esc(p)}</div><span class="note">Pricing…</span></div></div>`).join("");
    const clear = items.length
      ? `<div class="actions" style="padding:10px 16px 16px;border-top:1px solid var(--divider-color)">
          <button class="btn ghost small" data-act="clearall">Clear list</button></div>` : "";
    return add + pending + items.map((item) => this._item(item, chains)).join("") + clear;
  }

  /** Search results, merged so PAK'nSAVE and New World (same product IDs)
   * share one row with a price from each. */
  _resultsPanel(chains) {
    if (this._searching) {
      return `<div class="results"><div class="rhead">Searching ${chains.map((c) => CHAIN_INFO[c].name).join(", ")}…</div></div>`;
    }
    if (!this._results) return "";
    const rows = new Map();
    for (const c of chains) {
      for (const o of this._results[c] || []) {
        if (!o.product_id) continue;
        const key = c === "woolworths" ? `ww:${o.product_id}` : `fs:${o.product_id}`;
        const row = rows.get(key) || { ...o, chain: c, prices: {}, order: rows.size };
        row.prices[c] = o;
        rows.set(key, row);
      }
    }
    const list = [...rows.values()];
    const q = esc(this._query);
    const head = `<div class="rhead"><span style="flex:1">${list.length ? `${list.length} products for “${q}”` : `No products found for “${q}”`}</span>
      <button class="btn ghost small" data-act="addtext">Add “${q}” as typed</button>
      <button class="icon" data-act="closeres" aria-label="Close">✕</button></div>`;
    const body = list.map((r) => {
      const prices = Object.entries(r.prices);
      const cheapest = prices.length > 1 ? Math.min(...prices.map(([, o]) => o.price ?? Infinity)) : null;
      const chips = prices.map(([c, o]) => {
        const info = CHAIN_INFO[c];
        return `<span class="chip ${o.price === cheapest ? "low" : ""}"><span class="dot" style="display:inline-block;width:8px;height:8px;background:${info.color};margin-right:4px"></span>${money(o.price)}${o.by_weight ? "/kg" : ""}${o.deal ? ` <b style="color:#a78bfa">${o.deal === "club" ? "Club" : "Special"}</b>` : ""}</span>`;
      }).join("");
      const tag = r.size_match && r.size_match !== "unknown"
        ? `<span class="tag ${r.size_match}">${r.size_match === "exact" ? "right size" : r.size_match === "close" ? "close size" : "different size"}</span>` : "";
      const added = this._added.has(`${r.chain}:${r.product_id}`);
      return `<div class="res">
        <div><div class="rn"><a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.name)}</a> ${tag}</div>
          <div class="rm">${esc([r.size, unitPrice(r)].filter(Boolean).join(" · "))}</div></div>
        <div class="rp">${chips}</div>
        <div>${added ? `<span class="note">Added ✓</span>`
          : `<div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end">
              <button class="btn small" data-act="addprod" data-chain="${r.chain}" data-pid="${esc(r.product_id)}" data-found="${Object.keys(r.prices).join(",")}" data-name="${esc(this._listName(r))}">${r.by_weight ? "Add kg" : "Add"}</button>
              ${r.by_weight ? `<button class="btn small" data-act="addprod" data-each="1" data-chain="${r.chain}" data-pid="${esc(r.product_id)}" data-found="${Object.keys(r.prices).join(",")}" data-name="${esc(r.name)}">Add each</button>` : ""}
            </div>`}</div>
      </div>`;
    }).join("");
    return `<div class="results">${head}${body}</div>`;
  }

  /** What goes on the list: the full product name, plus the weight you asked
   * for when it's sold by the kg ("NZ Chicken Drumsticks 1.7kg"). */
  _listName(opt) {
    const m = this._query.match(/(\d+(?:\.\d+)?)\s*(kg|g)\b/i);
    return opt.by_weight && m ? `${opt.name} ${m[1]}${m[2].toLowerCase()}` : opt.name;
  }

  _item(item, chains) {
    const phrase = item.item;
    const qty = Number(item.quantity) || 1;
    const lines = chains.map((c) => item.stores?.[c]?.line_total).filter((v) => typeof v === "number");
    const cheapest = lines.length > 1 ? Math.min(...lines) : null;

    const rows = chains.map((c) => {
      const s = item.stores?.[c] || {};
      const info = CHAIN_INFO[c];
      const badge = `<span class="badge" style="background:${info.color};color:${info.ink}">${info.short}</span>`;
      if (s.not_here) {
        return `<div class="row">${badge}
          <div class="missing">Not buying at ${info.name}</div>
          <div><button class="btn ghost small" data-act="avail" data-phrase="${esc(phrase)}" data-chain="${c}" data-on="1">Undo</button></div></div>`;
      }
      if (!s.found) {
        return `<div class="row">${badge}
          <div class="missing">Not stocked or not found ·
            <a href="${esc(s.search_url)}" target="_blank" rel="noopener">search ${info.name}</a></div>
          <div></div></div>`;
      }
      const flags = [];
      if (s.locked) flags.push("🔒");
      if (s.confidence === "low") flags.push(`<span class="flag" title="Unsure match">⚠</span>`);
      if (s.size_match === "different") flags.push(`<span class="flag" title="Different size">≠ size</span>`);
      if (s.in_stock === false) flags.push(`<span class="flag">out of stock</span>`);
      if (s.deal) flags.push(dealTag(s.deal, s.was_price_nzd));
      const eachG = item.each_grams;
      const weightNote = s.by_weight && eachG
        ? `× ${qtyLabel(qty)} each (≈${((qty * eachG) / 1000).toFixed(1)} kg, estimate)`
        : s.by_weight && item.requested_size ? `× ${item.requested_size}` : "";
      const meta = [s.size, unitPrice(s), weightNote].filter(Boolean).join(" · ");
      const name = s.url
        ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a>`
        : esc(s.name);
      const isBest = cheapest !== null && s.line_total === cheapest;
      const showShelf = typeof s.price_nzd === "number" && s.line_total !== s.price_nzd;
      return `<div class="row">${badge}
        <div><div class="pname">${name} ${flags.join(" ")}</div><div class="meta">${esc(meta)}</div></div>
        <div style="display:flex;align-items:center;gap:6px">
          <div class="price ${isBest ? "best" : ""}">${money(s.line_total)}
            ${showShelf ? `<small>${money(s.price_nzd)}${s.by_weight ? "/kg" : " ea"}</small>` : ""}</div>
          <button class="icon" title="Don't buy this at ${info.name}" data-act="avail" data-phrase="${esc(phrase)}" data-chain="${c}" data-on="">✕</button>
        </div>
      </div>`;
    });

    const open = this._open === phrase;
    const loose = chains.some((c) => item.stores?.[c]?.found && item.stores[c].by_weight);
    const eachMode = loose && item.each_grams;
    const modeBar = loose
      ? `<div class="actions" style="align-items:center">
          <span class="note">Buy by</span>
          <button class="btn small ${eachMode ? "ghost" : ""}" data-act="mode" data-phrase="${esc(phrase)}" data-mode="weight">kg</button>
          <button class="btn small ${eachMode ? "" : "ghost"}" data-act="mode" data-phrase="${esc(phrase)}" data-mode="each">Each</button>
          ${eachMode ? `<button class="btn ghost small" data-act="eachg" data-phrase="${esc(phrase)}" data-g="${item.each_grams}">≈${Math.round(item.each_grams)} g each</button>` : ""}
        </div>` : "";
    return `<div class="item">
      <div class="item-head">
        <div class="item-name">${esc(item.search_text || phrase)}${item.requested_size ? `<span class="req">${esc(item.requested_size)}</span>` : ""}</div>
        <div class="qty">
          <button data-act="qty" data-phrase="${esc(phrase)}" data-delta="-1" aria-label="Fewer">−</button>
          <span>${eachMode ? `${Math.max(1, Math.ceil(qty))} each` : `×${qtyLabel(qty)}`}</span>
          <button data-act="qty" data-phrase="${esc(phrase)}" data-delta="1" aria-label="More">+</button>
        </div>
      </div>
      ${rows.join("")}
      ${modeBar}
      <div class="actions">
        <button class="btn ghost small" data-act="pick" data-phrase="${esc(phrase)}">${open ? "Close" : "Change product"}</button>
        <button class="btn ghost small" data-act="remove" data-phrase="${esc(phrase)}">Remove</button>
      </div>
      ${open ? this._picker(item, chains) : ""}
    </div>`;
  }

  _picker(item, chains) {
    const phrase = item.item;
    if (this._loading === phrase) return `<div class="picker"><div class="note">Searching the stores…</div></div>`;
    const blocks = chains.map((c) => {
      const info = CHAIN_INFO[c];
      const opts = item.options?.[c] || [];
      const cur = item.stores?.[c]?.product_id;
      const locked = item.stores?.[c]?.locked;
      const list = opts.length
        ? opts.map((o) => `<div class="opt ${o.product_id === cur ? "cur" : ""}">
            <div><a href="${esc(o.url)}" target="_blank" rel="noopener">${esc(o.name)}</a>
              ${o.size_match && o.size_match !== "unknown" ? `<span class="tag ${o.size_match}">${o.size_match === "exact" ? "right size" : o.size_match === "close" ? "close size" : "different size"}</span>` : ""}</div>
            <div class="p">${money(o.price)}${o.by_weight ? "/kg" : ""}${o.deal ? ` ${dealTag(o.deal, o.was_price)}` : ""}<small>${esc(unitPrice(o))}</small></div>
            <div>${o.product_id === cur
              ? `<span class="note">${locked ? "🔒 chosen" : "current"}</span>`
              : `<button class="btn small" data-act="select" data-phrase="${esc(phrase)}" data-chain="${c}" data-pid="${esc(o.product_id)}">Use</button>`}</div>
          </div>`).join("")
        : `<div class="note">No options yet — tap “Search again”. <a href="${esc(item.stores?.[c]?.search_url)}" target="_blank" rel="noopener">Search ${info.name}</a></div>`;
      return `<h4><span class="dot" style="background:${info.color}"></span>${info.name}
          ${locked ? `<button class="btn ghost small" style="margin-left:auto" data-act="clear" data-phrase="${esc(phrase)}" data-chain="${c}">Auto-match</button>` : ""}</h4>${list}`;
    });
    return `<div class="picker">
      ${blocks.join("")}
      <div class="actions"><button class="btn ghost small" data-act="search" data-phrase="${esc(phrase)}">Search again</button>
      <span class="note">Picking at PAK'nSAVE or New World also sets the other, unless you've already chosen there.</span></div>
    </div>`;
  }

  _specials(ids) {
    const items = this._attr(ids.specials, "items") || [];
    if (!items.length) return `<div class="empty">Nothing you usually buy is on special right now.</div>`;
    return items.map((s) => {
      const info = CHAIN_INFO[s.chain] || { name: s.chain, short: "?", color: "#888", ink: "#fff" };
      return `<div class="special">
        <span class="badge" style="background:${info.color};color:${info.ink}">${info.short}</span>
        <div class="n">${esc(s.name)}</div>
        <div><b>${money(s.now_price)}</b> ${typeof s.was_price === "number" ? `<s>${money(s.was_price)}</s>` : ""}</div>
      </div>`;
    }).join("");
  }

  _cart(ids, chains, totals, items) {
    const cart = this._hass.states[ids.cart];
    const pending = cart && cart.state !== "none" ? cart : null;
    const split = this._attr(ids.list, "split");
    let html = "";

    if (pending) {
      const a = pending.attributes || {};
      const name = CHAIN_INFO[pending.state]?.name || pending.state;
      html += `<div class="cart" style="border-bottom:1px solid var(--divider-color)">
        <div><b>Cart staged at ${esc(name)}</b> · ${money(a.total_nzd)} · ${a.item_count || 0} items</div>
        <div class="actions"><button class="btn small" data-act="approve">Add to ${esc(name)} trolley</button></div>
      </div>`;
    }

    if (!split || !items.length) {
      return html + `<div class="empty">Add items to the list, then split them across the stores here.</div>`;
    }

    const byPhrase = Object.fromEntries(items.map((i) => [i.item, i]));
    const multi = Object.keys(split.stores || {}).length > 1;
    let summary = `Split shop total <b>${money(split.split_total)}</b>`;
    if (split.best_single && typeof split.saving === "number") {
      summary += split.saving > 0.005
        ? ` — saves <b style="color:var(--success-color,#43a047)">${money(split.saving)}</b> vs everything at ${CHAIN_INFO[split.best_single].name} (${money(split.best_single_total)})`
        : ` — no saving over one shop at ${CHAIN_INFO[split.best_single].name}`;
    }
    html += `<div class="cart"><div>${summary}</div>
      <div class="note">Each item starts at its cheapest store. Move items with the store buttons, untick anything you don't want sent, then fill each trolley.
        Items already in a trolley are topped up to your list amount — never lowered or doubled — and anything else in the trolley is left alone. Nothing is ordered.</div>
      <div class="actions"><button class="btn ghost small" data-act="checktrolleys" ${this._busy ? "disabled" : ""}>↻ Check trolleys</button></div></div>`;

    for (const c of chains) {
      const group = split.stores?.[c];
      const trolley = split.trolleys?.[c];
      if (!group && !(trolley?.extras?.length)) continue;
      const info = CHAIN_INFO[c];
      const groupItems = group?.items || [];
      const inTrolley = trolley?.by_phrase || {};
      const carted = new Set(split.carted?.[c] || []);
      // With a fresh trolley read, "to do" = not in the trolley; otherwise
      // fall back to what we remember sending.
      const todo = groupItems.filter((p) => (trolley?.by_phrase ? !(p in inTrolley) : !carted.has(p))
        && !this._skip.has(`${c}|${p}`));
      const rows = groupItems.map((p) => {
        const it = byPhrase[p] || { item: p, stores: {} };
        const s = it.stores?.[c] || {};
        const moves = chains.filter((o) => o !== c && it.stores?.[o]?.found && it.stores[o].in_stock !== false)
          .map((o) => `<button class="btn ghost small" data-act="assign" data-phrase="${esc(p)}" data-chain="${o}">→ ${CHAIN_INFO[o].short} ${money(it.stores[o].line_total)}</button>`).join("");
        const reset = it.assigned_by_you
          ? `<button class="btn ghost small" data-act="assign" data-phrase="${esc(p)}" data-chain="">↺ cheapest</button>` : "";
        const ticked = !this._skip.has(`${c}|${p}`);
        return `<div class="row" style="grid-template-columns:28px minmax(0,1fr) auto">
          <input type="checkbox" ${ticked ? "checked" : ""} data-act="tick" data-chain="${c}" data-phrase="${esc(p)}"
            style="width:20px;height:20px;accent-color:var(--primary-color)" aria-label="Send to ${info.name} trolley">
          <div style="${ticked ? "" : "opacity:.5"}"><div class="pname">${p in inTrolley || (!trolley?.by_phrase && carted.has(p)) ? "✓ " : ""}${esc(it.search_text || p)}${it.requested_size ? ` <span class="req">${esc(it.requested_size)}</span>` : ""}</div>
            <div class="meta">${esc(s.name || "")}${p in inTrolley ? ` · <b>in trolley ×${qtyLabel(inTrolley[p])}</b>` : ""}</div>
            ${moves || reset ? `<div class="actions" style="margin-top:4px">${moves}${reset}</div>` : ""}</div>
          <div class="price">${money(s.line_total)}</div>
        </div>`;
      }).join("");
      const extras = trolley?.extras || [];
      const extrasHtml = extras.length
        ? `<div class="note" style="margin-top:8px">Also in your ${info.name} trolley, not on the list (left alone):
            ${extras.map((e) => `${esc(e.name)} ×${qtyLabel(Number(e.quantity) || 0)}`).join(", ")}</div>` : "";
      const checked = trolley?.checked_at
        ? `Trolley checked ${new Date(trolley.checked_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`
        : trolley?.error ? "Couldn't read the trolley" : "Trolley not checked yet";
      html += `<div class="item">
        <div class="item-head">
          <span class="badge" style="background:${info.color};color:${info.ink}">${info.short}</span>
          <div class="item-name">${info.name} · ${groupItems.length} item${groupItems.length === 1 ? "" : "s"}</div>
          <div class="price" style="font-weight:600">${money(group?.total)}</div>
        </div>
        ${rows}
        ${extrasHtml}
        <div class="actions" style="align-items:center">
          ${!groupItems.length ? "" : !todo.length && groupItems.some((p) => this._skip.has(`${c}|${p}`) && !(p in inTrolley))
            ? `<span class="note">Nothing ticked to send</span>`
            : todo.length
            ? `<button class="btn" data-act="trolley" data-chain="${c}" ${this._busy ? "disabled" : ""}>Add ${todo.length} to ${info.name} trolley</button>`
            : `<span class="note">✓ All in your ${info.name} trolley</span>
               <button class="btn ghost small" data-act="trolley" data-chain="${c}" data-again="1">Top up amounts</button>`}
          <span class="note" style="margin-left:auto">${checked}</span>
        </div>
      </div>`;
    }

    if (split.unassigned?.length) {
      html += `<div class="item"><div class="item-name">Not available anywhere</div>
        <div class="note">${split.unassigned.map((p) => esc(byPhrase[p]?.search_text || p)).join(", ")}</div></div>`;
    }
    if (!multi) {
      html += `<div class="cart"><div class="note">Everything is cheapest at one store right now.</div></div>`;
    }
    return html;
  }

  // ------------------------------------------------------------- actions

  _wire() {
    const root = this.shadowRoot;
    root.querySelectorAll("[data-tab]").forEach((el) =>
      el.addEventListener("click", () => {
        this._tab = el.dataset.tab;
        this._render();
        if (this._tab === "cart") this._checkTrolleys(false);
      }));
    root.querySelectorAll("[data-act]").forEach((el) =>
      el.addEventListener("click", (ev) => {
        ev.preventDefault();
        this._act(el.dataset);
      }));
    const add = root.querySelector("#add");
    if (add) add.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") this._act({ act: "find" });
    });
  }

  async _act(d) {
    const h = this._hass;
    try {
      switch (d.act) {
        case "find": {
          const text = (this.shadowRoot.querySelector("#add")?.value || "").trim();
          if (text.length < 2) return;
          await this._find(text);
          return;
        }
        case "addtext": {
          if (!this._query) return;
          this._pending.push(this._query);
          await h.callService(DOMAIN, "add_item", { item: this._query });
          this._clearSearch();
          return;
        }
        case "closeres":
          this._clearSearch();
          return;
        case "addprod": {
          this._added.add(`${d.chain}:${d.pid}`);
          this._render();
          this._pending.push(d.name);
          this._render();
          await h.callService(DOMAIN, "add_product", {
            chain: d.chain, product_id: d.pid, name: d.name,
            found_at: (d.found || d.chain).split(","),
          });
          if (d.each) {
            // Loose produce by count: switch to "each" straight away.
            await h.callService(DOMAIN, "set_buy_mode", { item: d.name, mode: "each" });
          }
          return;
        }
        case "remove":
          await h.callService(DOMAIN, "remove_item", { item: d.phrase });
          break;
        case "qty": {
          const items = this._attr(this._ids().list, "items") || [];
          const item = items.find((i) => i.item === d.phrase);
          const next = Math.max(1, Math.round((Number(item?.quantity) || 1) + Number(d.delta)));
          await h.callService(DOMAIN, "set_quantity", { phrase: d.phrase, quantity: next });
          break;
        }
        case "clearall":
          if (!confirm("Clear the whole grocery list?")) return;
          await h.callService(DOMAIN, "clear_list", {});
          break;
        case "pick": {
          this._open = this._open === d.phrase ? null : d.phrase;
          this._render();
          const item = (this._attr(this._ids().list, "items") || []).find((i) => i.item === d.phrase);
          const hasOptions = item && Object.values(item.options || {}).some((o) => o?.length);
          if (this._open && !hasOptions) await this._search(d.phrase);
          return;
        }
        case "search":
          await this._search(d.phrase);
          return;
        case "select":
          await h.callService(DOMAIN, "select_product", {
            phrase: d.phrase, chain: d.chain, product_id: d.pid,
          });
          break;
        case "clear":
          await h.callService(DOMAIN, "clear_selection", { phrase: d.phrase, chain: d.chain });
          break;
        case "build":
          await h.callService(DOMAIN, "build_cheapest_cart", {});
          break;
        case "checktrolleys":
          await this._checkTrolleys(true);
          return;
        case "mode":
          await h.callService(DOMAIN, "set_buy_mode", { item: d.phrase, mode: d.mode });
          break;
        case "eachg": {
          const v = prompt("About how many grams is one? (used to estimate the price — the store charges the actual weight)", d.g);
          const g = Number(v);
          if (!v || !Number.isFinite(g) || g < 5) return;
          await h.callService(DOMAIN, "set_buy_mode", { item: d.phrase, mode: "each", each_grams: g });
          break;
        }
        case "avail":
          await h.callService(DOMAIN, "set_store_availability", {
            phrase: d.phrase, chain: d.chain, available: !!d.on,
          });
          break;
        case "tick": {
          const key = `${d.chain}|${d.phrase}`;
          if (this._skip.has(key)) this._skip.delete(key);
          else this._skip.add(key);
          this._render();
          return;
        }
        case "assign":
          await h.callService(DOMAIN, "assign_store", { phrase: d.phrase, chain: d.chain || null });
          break;
        case "trolley": {
          const split = this._attr(this._ids().list, "split");
          const carted = new Set(split?.carted?.[d.chain] || []);
          const all = split?.stores?.[d.chain]?.items || [];
          const known = split?.trolleys?.[d.chain]?.by_phrase;
          const chosen = all.filter((p) => !this._skip.has(`${d.chain}|${p}`));
          const phrases = d.again ? chosen : chosen.filter((p) => (known ? !(p in known) : !carted.has(p)));
          if (!phrases.length) return;
          this._busy = true;
          this._render();
          try {
            const res = await h.callWS({
              type: "call_service", domain: DOMAIN, service: "add_to_trolley",
              service_data: { chain: d.chain, phrases }, return_response: true,
            });
            const r = res?.response || {};
            const parts = [`${(r.added || []).length} added to ${CHAIN_INFO[d.chain].name}`];
            if ((r.already || []).length) parts.push(`${r.already.length} already there`);
            if ((r.compare_only || []).length) parts.push(`${r.compare_only.length} to add by hand`);
            if ((r.added || []).some((a) => a.mode === "units" && String(a.product_id).includes("-KGM-"))) parts.push("loose items added as whole units");
            if ((r.skipped || []).length) parts.push(`${r.skipped.length} out of stock`);
            if ((r.errors || []).length) parts.push(`${r.errors.length} failed`);
            this._toast(parts.join(" · "));
          } finally {
            this._busy = false;
            this._sig = "";
            this._render();
          }
          return;
        }
        case "approve":
          await h.callService(DOMAIN, "approve_cart", {});
          break;
      }
    } catch (err) {
      console.error("[nz-grocery-card]", err);
      this.dispatchEvent(new CustomEvent("hass-notification", {
        detail: { message: `Grocery Compare: ${err.message || err}` }, bubbles: true, composed: true,
      }));
    }
  }

  /** Read the stores' trolleys — on demand, or when the Cart tab opens if
   * the last read is over a minute old. */
  async _checkTrolleys(force) {
    const split = this._attr(this._ids().list, "split");
    const times = Object.values(split?.trolleys || {}).map((t) => (t?.checked_at ? Date.parse(t.checked_at) : 0));
    const fresh = times.length && Math.min(...times) > Date.now() - 60000;
    if ((!force && fresh) || this._busy) return;
    this._busy = true;
    this._render();
    try {
      await this._hass.callService(DOMAIN, "check_trolleys", {});
    } catch (err) {
      console.error("[nz-grocery-card]", err);
    } finally {
      this._busy = false;
      this._sig = "";
      this._render();
    }
  }

  _toast(message) {
    this.dispatchEvent(new CustomEvent("hass-notification", {
      detail: { message }, bubbles: true, composed: true,
    }));
  }

  async _find(text) {
    this._query = text;
    this._results = null;
    this._added = new Set();
    this._searching = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "call_service", domain: DOMAIN, service: "search_products",
        service_data: { query: text }, return_response: true,
      });
      this._results = res?.response?.results || {};
    } catch (err) {
      console.error("[nz-grocery-card]", err);
      this._results = {};
    } finally {
      this._searching = false;
      this._render();
      const input = this.shadowRoot.querySelector("#add");
      if (input) input.value = text;
    }
  }

  _clearSearch() {
    this._query = "";
    this._results = null;
    this._added = new Set();
    const input = this.shadowRoot.querySelector("#add");
    if (input) input.value = "";
    this._render();
    const again = this.shadowRoot.querySelector("#add");
    if (again) again.value = "";
  }

  async _search(phrase) {
    this._loading = phrase;
    this._render();
    try {
      await this._hass.callService(DOMAIN, "find_options", { phrase });
    } finally {
      this._loading = null;
      this._sig = "";
      this._render();
    }
  }
}

customElements.define("nz-grocery-card", NzGroceryCard);

window.customCards = window.customCards || [];
window.customCards.push({
  type: "nz-grocery-card",
  name: "NZ Grocery Compare",
  description: "Size-aware price comparison across PAK'nSAVE, New World and Woolworths.",
  preview: false,
});
