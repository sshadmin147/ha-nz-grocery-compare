from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    ALL_CHAINS,
    CHAIN_PAKNSAVE,
    CHAIN_WOOLWORTHS,
    CONF_ENABLED_CHAINS,
    CONF_FOODSTUFFS_EMAIL,
    CONF_FOODSTUFFS_PASSWORD,
    CONF_PRIMARY_CHAIN,
    CONF_WOOLWORTHS_EMAIL,
    CONF_WOOLWORTHS_PASSWORD,
    CONF_WOOLWORTHS_STORE_ID,
    DOMAIN,
    FOODSTUFFS_CHAINS,
    STORE_ID_KEYS,
)
from .cookie_store import CookieJar, CookieStore
from .foodstuffs import FoodstuffsClient, FoodstuffsCookieExpiredError
from .login_client import InvalidCredentialsError, LoginClient, LoginError
from .product_map import ProductMap
from .resolver import NOT_AT_STORE, ShoppingListManager
from .sizing import describe, line_cost, parse_request
from .woolworths import CookieExpiredError, WoolworthsClient, present_name

_LOGGER = logging.getLogger(__name__)

RESOLUTION_TTL = 6 * 3600  # re-match each item at least this often (s)
SPECIALS_TTL = 3600
DEFAULT_EACH_GRAMS = 200  # a medium potato/onion/apple; only for estimates  # specials change weekly; an hour is plenty (s)

# Minimum gap between browser logins for one chain. Guards against a re-login
# storm: a fresh Club+ login invalidates the previous session, so hammering
# logins logs the account out over and over.
_RELOGIN_COOLDOWN_S = 90

# Foodstuffs tokens idle-expire ~30 min in. Proactively refreshing a bit
# before that (via the same get-current-user call the client already makes)
# means a fetch after a quiet gap doesn't have to 401 first.
_FOODSTUFFS_TOKEN_MAX_AGE_S = 25 * 60

type NzGroceryConfigEntry = ConfigEntry[NzGroceryCoordinator]


class NzGroceryCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: NzGroceryConfigEntry,
        addon_url: str,
        addon_token: str,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(hours=24),
            # List edits should show within a couple of seconds, not after the
            # default 10 s cooldown.
            request_refresh_debouncer=Debouncer(
                hass, _LOGGER, cooldown=1.5, immediate=True
            ),
        )
        # {phrase: (resolution per chain, resolved_at)} — matching is the slow
        # part (searches, detail and barcode look-ups per item), so a phrase is
        # only re-matched when it's new, its pick changed, or it's 6 h old.
        # Prices are still fetched fresh every refresh (one batch per store).
        self._resolution_cache: dict[str, tuple[dict[str, Any], float]] = {}
        self._specials_cache: tuple[list[dict[str, Any]], float] | None = None
        # {chain: {product_id: (now, was)}} — every offer on the account's
        # relevantOffers feed (Club Deals included). Applied to prices so a
        # Club Deal shows its member price even if the price feed omits it.
        self._offers: dict[str, dict[str, tuple[float, float | None]]] = {}
        # The grocery list itself — owned by this integration and edited only
        # from the card (or its add_item/remove_item services). Insertion order
        # is list order. Not tied to Home Assistant's shopping list.
        self.items: list[str] = []
        self._needs_import = False
        self._list_store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.list.{entry.entry_id}"
        )
        # Last good data + matches, so a restart shows prices straight away and
        # doesn't re-match every item.
        self._snapshot_store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.snapshot.{entry.entry_id}"
        )
        self.entry = entry

        self.login_client = LoginClient(
            async_get_clientsession(hass), addon_url, addon_token
        )

        self.woolworths: WoolworthsClient | None = None
        self.foodstuffs: dict[str, FoodstuffsClient] = {}

        enabled = entry.data.get(CONF_ENABLED_CHAINS, [])
        if CHAIN_WOOLWORTHS in enabled:
            store_id = entry.data.get(CONF_WOOLWORTHS_STORE_ID) or None
            self.woolworths = WoolworthsClient({}, store_id=store_id)
            self._wire_cookie_rotation(CHAIN_WOOLWORTHS, self.woolworths)

        enabled_foodstuffs = FOODSTUFFS_CHAINS.intersection(enabled)
        for banner in enabled_foodstuffs:
            store_id = entry.data.get(STORE_ID_KEYS[banner], "")
            if store_id:
                client = FoodstuffsClient(banner, store_id, cookies={})
                self._wire_cookie_rotation(banner, client)
                self.foodstuffs[banner] = client
            else:
                _LOGGER.warning(
                    "Foodstuffs banner %r enabled but no store selected — skipping",
                    banner,
                )

        self.product_map = ProductMap(hass, entry.entry_id)
        self.resolver = ShoppingListManager(product_map=self.product_map)

        self.pending_cart: dict | None = None
        self.schedule_time: str | None = None
        self._schedule_unsub = None
        self._rebuild_map_unsub = None
        self._cookies = CookieStore(hass, entry.entry_id)

        # Per-phrase quantities (default 1, only >1 stored). Lives here, not
        # in the todo list, so item text stays clean for the resolver.
        self.quantities: dict[str, float] = {}
        self._qty_store: Store[dict[str, float]] = Store(
            hass, 1, f"{DOMAIN}.quantities.{entry.entry_id}"
        )
        self._qty_loaded = False

        # Which store each item goes in when splitting the shop. Only manual
        # overrides are stored; everything else goes to its cheapest store.
        self.store_choice: dict[str, str] = {}
        self._choice_store: Store[dict[str, str]] = Store(
            hass, 1, f"{DOMAIN}.store_choice.{entry.entry_id}"
        )
        # {phrase: estimated grams each} for loose produce bought by count.
        self.buy_each: dict[str, float] = {}
        self._each_store: Store[dict[str, float]] = Store(
            hass, 1, f"{DOMAIN}.buy_each.{entry.entry_id}"
        )
        # {chain: {phrase: iso time}} — what was put in each trolley. Saved,
        # so a restart doesn't forget and offer to send it again.
        self.carted: dict[str, dict[str, str]] = {}
        self._carted_store: Store[dict[str, dict[str, str]]] = Store(
            hass, 1, f"{DOMAIN}.carted.{entry.entry_id}"
        )
        # {chain: {"lines": {product_id: {...}}, "checked_at": iso}} — the
        # online trolley as last read, for showing what's already in it.
        self.trolleys: dict[str, dict[str, Any]] = {}

        # Re-login throttle: one lock + one cooldown deadline per chain.
        self._login_locks: dict[str, asyncio.Lock] = {}
        self._login_cooldown_until: dict[str, float] = {}
        # Chains that gave up this cycle. Held out of the fetch so the
        # surviving chains still produce data; cleared at the start of the
        # next tick so a chain gets a clean go every time.
        self._degraded_chains: set[str] = set()

        # When a Foodstuffs chain's token was last confirmed fresh — drives
        # the proactive refresh in _async_update_data.
        self._foodstuffs_token_refreshed_at: dict[str, float] = {}

    def _wire_cookie_rotation(
        self, chain: str, client: FoodstuffsClient | WoolworthsClient
    ) -> None:
        """Persist a chain's jar whenever the shop rotates session cookies.

        Both chains rotate cookies via Set-Cookie during normal use; a jar
        frozen at login time goes stale (Foodstuffs ~30 min, Woolworths on
        its strict /shoppers/my endpoints). Saving each rotation keeps the
        persisted jar live, so restarts resume the session instead of
        costing a browser login.
        """

        def _on_rotated(domain: str, cookies: dict[str, str]) -> None:
            self.hass.async_create_task(
                self._async_save_rotated(chain, domain, cookies)
            )

        client.on_cookies_rotated = _on_rotated

    async def _async_save_rotated(
        self, chain: str, domain: str, cookies: dict[str, str]
    ) -> None:
        saved = self._cookies.get(chain)
        if saved is None:
            # Jar was dropped (dead session) — don't resurrect it.
            return
        await self._cookies.async_set(chain, {**saved, domain: cookies})

    def _credentials_for(self, chain: str) -> tuple[str, str] | None:
        """Return (email, password) for a chain, or None if not configured."""
        if chain == CHAIN_WOOLWORTHS:
            email = self.entry.data.get(CONF_WOOLWORTHS_EMAIL)
            password = self.entry.data.get(CONF_WOOLWORTHS_PASSWORD)
        else:
            email = self.entry.data.get(CONF_FOODSTUFFS_EMAIL)
            password = self.entry.data.get(CONF_FOODSTUFFS_PASSWORD)
        if not email or not password:
            return None
        return email, password

    async def async_refresh_login(self, chain: str) -> bool:
        """Ask the add-on for a fresh cookie jar for one chain.

        Throttled: a per-chain lock serialises logins so concurrent 401s can't
        each spawn a browser, and a cooldown stops a chain re-logging in more
        than once per window. Without this, expiries on many paths stormed the
        add-on — and each fresh Club+ login logged the previous session out.

        Returns True on success, False when creds are wrong / add-on refuses.
        Raises LoginError on transport failures — callers decide whether to
        surface those as UpdateFailed or swallow.
        """
        lock = self._login_locks.setdefault(chain, asyncio.Lock())
        async with lock:
            now = self.hass.loop.time()
            if now < self._login_cooldown_until.get(chain, 0.0):
                _LOGGER.debug(
                    "Skipping %s re-login — one was attempted < %ds ago",
                    chain, _RELOGIN_COOLDOWN_S,
                )
                # Report whatever state that recent attempt left us in.
                return self.is_signed_in(chain)
            self._login_cooldown_until[chain] = now + _RELOGIN_COOLDOWN_S
            return await self._perform_refresh_login(chain)

    async def _perform_refresh_login(self, chain: str) -> bool:
        """The actual add-on login. Only called under the per-chain lock."""
        creds = self._credentials_for(chain)
        if not creds:
            _LOGGER.warning("No credentials stored for %s — cannot refresh", chain)
            return False
        email, password = creds
        try:
            cookies = await self.login_client.login(chain, email, password)
        except InvalidCredentialsError as err:
            _LOGGER.warning("Add-on rejected %s credentials: %s", chain, err)
            # The jar (if any) is dead — drop it so the login sensor stops
            # claiming we're signed in while reauth is pending.
            # Drop the dead jar so the login sensor reflects reauth is pending.
            await self._cookies.async_drop(chain)
            self.async_update_listeners()
            return False

        await self._apply_cookies(chain, cookies)
        await self._cookies.async_set(chain, cookies)
        _LOGGER.info("Refreshed login for %s", chain)
        self.async_update_listeners()
        return True

    async def _apply_cookies(self, chain: str, cookies: CookieJar) -> None:
        """Push a cookie jar into a chain's client and bind its store.

        Raises CookieExpiredError / FoodstuffsCookieExpiredError if the shop
        rejects the jar — that's how a restored-but-dead jar gets caught.
        Other set_store failures are only a warning: prices may be from the
        wrong store, but the session itself is fine.
        """
        if chain == CHAIN_WOOLWORTHS and self.woolworths:
            client = self.woolworths
            client.update_cookies(cookies)
            if not client.store_id:
                _LOGGER.debug("Woolworths: no store configured, skipping set_store")
                return
        elif chain in self.foodstuffs:
            client = self.foodstuffs[chain]
            client.update_cookies(cookies)
        else:
            return

        try:
            await client.set_store()
        except (CookieExpiredError, FoodstuffsCookieExpiredError):
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("%s set_store failed (prices may be wrong): %s", chain, err)

        if chain in self.foodstuffs:
            self._foodstuffs_token_refreshed_at[chain] = self.hass.loop.time()

    async def _restore_or_login(self, chain: str) -> None:
        """Reuse a saved cookie jar if we have a fresh one, else log in.

        This is what keeps a Home Assistant restart from costing ~30s of
        headless browser per chain.
        """
        saved = self._cookies.get(chain)
        if saved is None:
            await self._require_login(chain)
            return

        _LOGGER.debug("Reusing saved cookies for %s — no browser login needed", chain)
        try:
            await self._apply_cookies(chain, saved)
        except (CookieExpiredError, FoodstuffsCookieExpiredError):
            _LOGGER.info("Saved cookies for %s are dead — logging in again", chain)
            await self._cookies.async_drop(chain)
            await self._require_login(chain)

    def _primary_chain(self) -> str | None:
        """Return the primary shopping chain for history seeding.

        Uses CONF_PRIMARY_CHAIN if set; otherwise defaults to the first
        enabled chain in preference order (Woolworths → PAK'nSAVE → New World).
        """
        clients = self._build_clients()
        explicit = self.entry.data.get(CONF_PRIMARY_CHAIN)
        if explicit and explicit in clients:
            return explicit
        for chain in ALL_CHAINS:
            if chain in clients:
                return chain
        return None

    async def _seed_product_map(self) -> None:
        """Seed the barcode map from primary-chain purchase history.

        Background task."""
        primary = self._primary_chain()
        if not primary:
            _LOGGER.warning("ProductMap: no enabled chain to seed from")
            return
        clients = self._build_clients()
        primary_client = clients.get(primary)
        if not primary_client:
            return
        await self.product_map.seed_from_history(primary, primary_client, clients)

    async def async_load_local(self) -> None:
        """Load what's on disk: aliases, cookies, product map, past matches,
        and the last good data so the card has something to show at once.

        Quick (local files only), so setup can await it without holding up
        Home Assistant's start.
        """
        await self.resolver.async_load_aliases(self.hass)
        await self._cookies.async_load()
        await self.product_map.async_load()
        self.quantities = await self._qty_store.async_load() or {}
        self.store_choice = await self._choice_store.async_load() or {}
        self.carted = await self._carted_store.async_load() or {}
        self.buy_each = await self._each_store.async_load() or {}
        self._qty_loaded = True
        stored = await self._list_store.async_load()
        if stored is not None:
            self.items = [str(i) for i in stored.get("items", []) if str(i).strip()]
        else:
            # First run of this version: the shopping list is imported once in
            # async_start (it may not be loaded yet during setup).
            self._needs_import = True
        saved = await self._snapshot_store.async_load() or {}
        self._resolution_cache = {
            p: (row[0], float(row[1]))
            for p, row in (saved.get("resolutions") or {}).items()
            if isinstance(row, list) and len(row) == 2
        }
        if saved.get("data"):
            self.data = saved["data"]

    async def async_start(self) -> None:
        """Everything slow, run in the background after setup has returned:
        supermarket logins (in parallel), then the first refresh."""
        if self._needs_import:
            # Bring over whatever was on Home Assistant's shopping list, once.
            self.items = await self._import_shopping_list()
            await self._list_store.async_save({"items": self.items})
            self._needs_import = False
        await self._async_login_all()
        await self.async_refresh()

    async def _async_login_all(self) -> None:
        # A chain that can't log in must not stop the others: degrade it and
        # carry on; the next refresh retries it. Chains log in in parallel —
        # a headless-browser login is ~15 s each.
        async def one(chain: str) -> None:
            try:
                await self._restore_or_login(chain)
            except UpdateFailed as err:
                self._degrade(chain, f"could not log in at startup: {err}")
            except Exception as err:  # noqa: BLE001
                self._degrade(chain, f"login error at startup: {err}")

        await asyncio.gather(*(one(chain) for chain in self._build_clients()))

        # Seed the barcode map in the background so it doesn't delay startup.
        # The map supersedes the old per-chain "usuals" cache — no separate
        # load_usual step is needed here any more.
        # It's idempotent, so only needed when the map is empty — the weekly
        # rebuild keeps it current; re-seeding on every restart cost ~20 s of
        # product look-ups competing with the first refresh.
        if self.product_map.size == 0:
            self.hass.async_create_task(self._seed_product_map())

        # Weekly map rebuild — keeps the map current as purchase history drifts.
        # _seed_product_map is idempotent: new items are added, existing entries
        # (and their learned phrases[]) are preserved/updated, removed items
        # retain their entries (they may still be in the map from prior buys).
        self._rebuild_map_unsub = async_track_time_interval(
            self.hass,
            self._async_weekly_rebuild,
            timedelta(weeks=1),
        )

    async def _async_weekly_rebuild(self, _now=None) -> None:
        """Weekly callback: reseed the product map from primary-chain history."""
        _LOGGER.info("ProductMap: weekly rebuild starting")
        self.hass.async_create_task(self._seed_product_map())

    async def async_rebuild_map(self) -> None:
        self.forget_resolution()
        await self._async_rebuild_map_inner()

    async def _async_rebuild_map_inner(self) -> None:
        """On-demand map rebuild (service handler)."""
        _LOGGER.info("ProductMap: on-demand rebuild requested")
        await self._seed_product_map()

    async def async_check_logins(self) -> None:
        """Probe each chain's session; only re-login the ones that are dead.

        Root rule: if we're still logged in, leave the session alone. A fresh
        Club+ login invalidates the previous working session, so an
        unconditional re-login is actively harmful. Only a clear session-expired
        signal triggers a re-login; any other probe error (e.g. a network blip)
        is left untouched. Failures are logged, not raised.
        """
        for chain, client in self._build_clients().items():
            try:
                await client.check_authed()
            except (CookieExpiredError, FoodstuffsCookieExpiredError):
                _LOGGER.info("%s session check failed — re-logging in", chain)
                try:
                    await self._require_login(chain)
                except UpdateFailed as err:
                    _LOGGER.warning("Re-login failed for %s: %s", chain, err)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug(
                    "%s session check errored — leaving session alone: %s",
                    chain, err,
                )
        await self.async_request_refresh()

    async def _require_login(self, chain: str) -> None:
        """Refresh login or raise UpdateFailed / trigger reauth."""
        try:
            ok = await self.async_refresh_login(chain)
        except LoginError as err:
            raise UpdateFailed(f"Login add-on unreachable: {err}") from err
        if not ok:
            self.entry.async_start_reauth(self.hass, context={"chain": chain})
            raise UpdateFailed(f"{chain} login rejected — reauth required")

    def _build_clients(self) -> dict:
        """Every configured client, degraded or not.

        Entity creation, session checks and reauth all use this — a chain
        that failed one fetch still exists and still deserves a relogin.
        """
        clients = {}
        if self.woolworths:
            clients[CHAIN_WOOLWORTHS] = self.woolworths
        clients.update(self.foodstuffs)
        return clients

    def _live_clients(self) -> dict:
        """Clients still standing this cycle. Fetch path only."""
        return {
            c: v
            for c, v in self._build_clients().items()
            if c not in self._degraded_chains
        }

    @property
    def active_chains(self) -> list[str]:
        """Return the chains that are enabled and have a usable client."""
        return list(self._build_clients())

    def is_signed_in(self, chain: str) -> bool:
        """Return True when we hold a live cookie jar for a chain.

        No jar means the next tick has to log in again; a rejected login means
        reauth is pending. The saved jar is the right state to surface.
        """
        return self._cookies.get(chain) is not None

    def set_pending_cart(self, cart: dict[str, Any] | None) -> None:
        """Stage or clear the pending cart.

        Cart staging happens in a service call, not a coordinator tick, so
        entities must be notified by hand.
        """
        self.pending_cart = cart
        self.async_update_listeners()

    async def _fetch_specials_alerts(self) -> list[dict[str, Any]]:
        """Fetch specials from all chains and intersect with the product map.

        Only items the user has actually bought before (i.e. they're in the map)
        are returned, each as:
          {name, chain, now_price, was_price, saving, barcode, product_id}
        Errors per-chain are swallowed so a single chain failure doesn't block.
        """
        alerts: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()  # (barcode, chain)

        for chain, client in self._live_clients().items():
            try:
                specials = await client.get_specials()
            except Exception:
                _LOGGER.debug("Specials fetch failed for %s", chain)
                continue

            offers = self.__dict__.setdefault("_offers", {}).setdefault(chain, {})
            offers.clear()
            for s in specials:
                pid = str(s.get("product_id") or "")
                if pid and isinstance(s.get("now_price"), (int, float)):
                    offers[pid] = (float(s["now_price"]), s.get("was_price"))

            for s in specials:
                barcode = str(s.get("barcode") or "").strip()
                if not barcode and s.get("product_id"):
                    # Foodstuffs offers carry no GTIN — resolve via the map.
                    barcode = self.product_map.find_gtin_by_product_id(
                        chain, str(s["product_id"])
                    ) or ""
                if not barcode:
                    continue
                if (barcode, chain) in seen:
                    continue

                entry = self.product_map.get_by_barcode(barcode)
                if not entry:
                    continue  # not a usual — skip

                seen.add((barcode, chain))
                now = s.get("now_price")
                was = s.get("was_price")
                saving = (
                    round(was - now, 2)
                    if was is not None and now is not None
                    else None
                )
                product_id = (
                    s.get("product_id")
                    or entry.get("chains", {}).get(chain)
                )
                name = s.get("name") or entry.get("name")
                if chain == CHAIN_WOOLWORTHS:
                    name = present_name(name)
                alerts.append({
                    "name": name,
                    "chain": chain,
                    "now_price": now,
                    "was_price": was,
                    "saving": saving,
                    "barcode": barcode,
                    "product_id": str(product_id) if product_id else None,
                })

        return alerts

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from grocery chain clients.

        A tick only does a fresh login when the saved cookie jar has aged out.
        Foodstuffs chains with a stale-ish token also get a cheap proactive
        refresh up front (see `_proactively_refresh_foodstuffs`), since after
        any quiet gap both banners routinely come back anonymous together.

        A mid-run session expiry on any chain triggers an immediate re-login
        and one same-cycle retry, per chain — so one chain dying (or two
        chains dying in the same cycle) doesn't blank every chain's entities
        while waiting for the next scheduled tick. Only a relogin that fails
        outright, or the SAME chain dying again right after being refreshed,
        is a real failure worth surfacing as UpdateFailed.
        """
        if not self._qty_loaded:
            self.quantities = await self._qty_store.async_load() or {}
            self.store_choice = await self._choice_store.async_load() or {}
            self.carted = await self._carted_store.async_load() or {}
            self._qty_loaded = True

        # Every chain gets a fresh go each tick — yesterday's failure must not
        # keep a working chain benched.
        self._degraded_chains = set()

        for chain in list(self._build_clients()):
            if self._cookies.get(chain) is None:
                try:
                    await self._require_login(chain)
                except UpdateFailed as err:
                    self._degrade(chain, str(err))

        await self._proactively_refresh_foodstuffs()

        relogged_this_cycle: set[str] = set()
        # +1 so the very last relogin still gets one retry. Each pass either
        # relogs a chain in or degrades one, so this always terminates.
        max_iterations = len(self._live_clients()) + 1
        for _ in range(max_iterations):
            if not self._live_clients():
                break
            try:
                data = await self._fetch_once()
                data["degraded_chains"] = sorted(self._degraded_chains)
                return data
            except CookieExpiredError as err:
                await self._recover_or_degrade(
                    CHAIN_WOOLWORTHS, err, relogged_this_cycle
                )
            except FoodstuffsCookieExpiredError as err:
                banner = err.banner or CHAIN_PAKNSAVE
                await self._recover_or_degrade(banner, err, relogged_this_cycle)

        # Only now is this a real failure: nothing is left to price against.
        raise UpdateFailed(
            "All chains failed this cycle — retrying next tick"
        )

    async def _proactively_refresh_foodstuffs(self) -> None:
        """Refresh Foodstuffs tokens that are close to their ~30 min idle expiry.

        Reuses `check_authed()` — the same get-current-user call the client
        already makes for a normal authed request — so a fetch after a quiet
        gap doesn't have to 401 first. Best-effort: any failure is swallowed
        and left for the normal fetch + relogin path to handle.
        """
        now = self.hass.loop.time()
        for chain, client in self.foodstuffs.items():
            if not self.is_signed_in(chain):
                continue
            last = self._foodstuffs_token_refreshed_at.get(chain, 0.0)
            if now - last < _FOODSTUFFS_TOKEN_MAX_AGE_S:
                continue
            try:
                await client.check_authed()
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Proactive token refresh failed for %s: %s", chain, err)
                continue
            self._foodstuffs_token_refreshed_at[chain] = now

    async def _fetch_once(self) -> dict[str, Any]:
        """One resolve+price+specials pass. Raises the chain's cookie-expiry
        error un-caught so the caller can recover and retry."""
        now = time.time()
        phrases = list(self.items)
        stale = [
            p for p in phrases
            if p not in self._resolution_cache
            or now - self._resolution_cache[p][1] > RESOLUTION_TTL
        ]
        fresh: dict[str, Any] = {}
        if stale:
            fresh = await self.resolver.resolve_all(
                self.hass,
                clients=self._live_clients(),
                primary_chain=self._primary_chain(),
                phrases=stale,
            )
            for phrase, per_chain in fresh.items():
                self._resolution_cache[phrase] = (per_chain, now)
        live = set(phrases)
        for phrase in set(self._resolution_cache) - live:
            del self._resolution_cache[phrase]
        resolved = {p: dict(self._resolution_cache[p][0]) for p in phrases
                    if p in self._resolution_cache}

        # Offers first: they carry Club Deal prices that get applied below.
        if self._specials_cache is None or now - self._specials_cache[1] > SPECIALS_TTL:
            self._specials_cache = (await self._fetch_specials_alerts(), now)
        prices = await self._fetch_prices(resolved)
        prices = await self._substitute_out_of_stock(resolved, prices)
        self._apply_offers(prices)
        # Quantities, store choices and the like are tidied when an item is
        # removed (async_remove_item), never by comparing against the list.
        basket_totals = self._compute_basket_totals(prices)
        specials_alerts = self._specials_cache[0]
        self._snapshot_store.async_delay_save(self._snapshot, 5)
        return {
            "resolved": resolved,
            "prices": prices,
            "basket_totals": basket_totals,
            "specials_alerts": specials_alerts,
            "quantities": dict(self.quantities),
            "shortlists": _copy_shortlists(self.resolver.shortlists),
            "primary_chain": self._primary_chain(),
        }

    async def _recover_or_degrade(
        self, chain: str, err: Exception, relogged_this_cycle: set[str]
    ) -> None:
        """Re-login `chain` right now. Returns normally (letting the caller
        retry _fetch_once immediately, same cycle) only on a successful
        relogin for a chain that hasn't already used its one relogin this
        cycle. The budget is per chain: a cycle where newworld relogs in then
        paknsave relogs in is two separate, independent successes, not a
        shared two-attempt limit.

        Every other outcome — rejected creds, an unreachable add-on, or the
        SAME chain dying again straight after its own relogin — drops just
        that chain for the rest of the cycle. It does NOT fail the update:
        one chain's login problem must never blank the chains that are
        working. `_async_update_data` raises only once nothing is left.
        """
        already_relogged = chain in relogged_this_cycle
        result = await self._retry_after_relogin(chain, err)
        if result is False:
            self._degrade(chain, "login rejected — reauth required")
            return
        if result is None:
            self._degrade(chain, "login add-on unreachable")
            return
        # result is True: relogin succeeded.
        if already_relogged:
            self._degrade(chain, "session died again right after a relogin")
            return
        relogged_this_cycle.add(chain)

    def _degrade(self, chain: str, why: str) -> None:
        """Hold `chain` out of the rest of this cycle, keeping the others."""
        _LOGGER.warning(
            "%s dropped from this update (%s) — other chains continue", chain, why
        )
        self._degraded_chains.add(chain)

    async def _retry_after_relogin(self, chain: str, err: Exception) -> bool | None:
        """Silent re-login on 401/403. Returns:
          - True  → cookies refreshed
          - False → creds rejected (reauth started)
          - None  → add-on transport failure (caller re-raises)
        """
        _LOGGER.info("Session expired for %s (%s) — re-logging in", chain, err)
        try:
            ok = await self.async_refresh_login(chain)
        except LoginError as boom:
            _LOGGER.warning("Login add-on unreachable during retry: %s", boom)
            return None
        if not ok:
            self.entry.async_start_reauth(self.hass, context={"chain": chain})
            return False
        return True

    async def _fetch_prices(self, resolved: dict[str, Any]) -> dict[str, Any]:
        """Fetch a per-chain price row for every resolved item.

        `resolved` shape is `{phrase: {chain: {product_id, confidence, reason}}}`.
        The confidence + reason ride along on each price row so the sensor
        (and, from Phase 5, the card) can flag anything needing approval.
        """
        prices: dict[str, Any] = {}

        # Woolworths — one batched pass over a shared client. get_prices
        # bounds concurrency, retries once, and warns on residual failures;
        # an unbounded per-item gather of fresh clients had Akamai dropping
        # a random handful of items every cycle. Session expiry raises
        # through so _async_update_data can re-login.
        if self.woolworths:
            ww_items = [
                (phrase, chain_ids[CHAIN_WOOLWORTHS])
                for phrase, chain_ids in resolved.items()
                if chain_ids.get(CHAIN_WOOLWORTHS)
            ]
            if ww_items:
                try:
                    by_id = await self.woolworths.get_prices(
                        [res["product_id"] for _, res in ww_items]
                    )
                except CookieExpiredError:
                    raise
                except Exception as err:  # noqa: BLE001
                    # A network blip is not a dead session: no prices this
                    # tick, no re-login.
                    _LOGGER.debug("Woolworths price fetch failed: %s", err)
                    by_id = {}
                for phrase, resolution in ww_items:
                    product_id = resolution["product_id"]
                    result = by_id.get(product_id)
                    prices.setdefault(phrase, {})[CHAIN_WOOLWORTHS] = (
                        _price_row(
                            phrase,
                            CHAIN_WOOLWORTHS,
                            product_id,
                            {
                                **result,
                                "name": present_name(
                                    result.get("name") or result.get("displayName")
                                ),
                            },
                            result.get("price"),
                            resolution,
                        )
                        if result
                        else None
                    )

        for banner, client in self.foodstuffs.items():
            banner_items = [
                (phrase, chain_ids[banner])
                for phrase, chain_ids in resolved.items()
                if chain_ids.get(banner)
            ]
            if not banner_items:
                continue
            try:
                results = await client.get_prices(
                    [res["product_id"] for _, res in banner_items]
                )
                by_id = {r["id"]: r for r in results}
            except FoodstuffsCookieExpiredError:
                # Same lesson as the Woolworths branch above: an expired
                # session must reach _async_update_data so it can re-login,
                # not be swallowed into "no prices this tick".
                raise
            except Exception:
                _LOGGER.debug("Foodstuffs price fetch failed for banner %s", banner)
                by_id = {}
            for phrase, resolution in banner_items:
                product_id = resolution["product_id"]
                result = by_id.get(product_id)
                prices.setdefault(phrase, {})[banner] = (
                    _price_row(
                        phrase,
                        banner,
                        product_id,
                        result,
                        result["price_nzd"],
                        resolution,
                    )
                    if result
                    else None
                )

        return prices

    @staticmethod
    def _is_unavailable(item: dict[str, Any] | None) -> bool:
        """True when a priced row is out of stock or has no real price.

        A $0 grocery price is never genuine — it's how an unavailable line
        slips through and, worse, wins a cheapest-chain comparison. Treated the
        same as an explicit out-of-stock flag.
        """
        if not item:
            return False
        return item.get("in_stock") is False or item.get("price_nzd") == 0

    async def _substitute_out_of_stock(
        self, resolved: dict[str, Any], prices: dict[str, Any]
    ) -> dict[str, Any]:
        """Re-resolve any out-of-stock pick to the next-best, once.

        The resolver commits to one product per chain with no knowledge of
        stock, so an out-of-stock first choice (e.g. the usual milk) would
        otherwise sit there at $0. Collect the unavailable picks, re-resolve
        the list once while excluding exactly those product IDs, and splice the
        substitutes back in. A single pass — a substitute that's also out of
        stock is left as-is rather than looping.
        """
        exclude: dict[str, dict[str, set[str]]] = {}
        for phrase, chain_data in prices.items():
            for chain, item in chain_data.items():
                # Something you chose stays chosen: show it out of stock rather
                # than quietly swapping in a different (often wrong) product.
                if self.resolver.has_alias(phrase, chain):
                    continue
                if self._is_unavailable(item):
                    exclude.setdefault(phrase, {}).setdefault(chain, set()).add(
                        item["product_id"]
                    )
        if not exclude:
            return prices

        resolved2 = await self.resolver.resolve_all(
            self.hass,
            clients=self._live_clients(),
            primary_chain=self._primary_chain(),
            exclude=exclude,
            phrases=list(exclude),
        )
        prices2 = await self._fetch_prices(resolved2)

        for phrase, chains in exclude.items():
            for chain in chains:
                new_item = prices2.get(phrase, {}).get(chain)
                if new_item is not None:
                    resolved[phrase][chain] = resolved2[phrase][chain]
                    prices[phrase][chain] = new_item
                    cached = self._resolution_cache.get(phrase)
                    if cached:
                        cached[0][chain] = resolved2[phrase][chain]
        return prices

    def quantity_for(self, phrase: str) -> float:
        """The wanted amount for a list phrase (default 1).

        Fractional amounts are allowed — they matter for per-kg lines.
        """
        qty = self.quantities.get(phrase, 1)
        return qty if qty and qty > 0 else 1

    async def async_set_quantity(self, phrase: str, quantity: float) -> None:
        """Set how many of a list item to buy, and re-total immediately.

        Quantity 1 is the default so it's stored as an absence. Totals are
        recomputed from the prices already in hand and pushed straight to the
        sensors — no network round-trip, the card updates within a beat.
        """
        if quantity <= 0 or quantity == 1:
            self.quantities.pop(phrase, None)
        else:
            self.quantities[phrase] = quantity
        await self._qty_store.async_save(self.quantities)
        if self.data:
            self.async_set_updated_data({
                **self.data,
                "basket_totals": self._compute_basket_totals(
                    self.data.get("prices", {})
                ),
                "quantities": dict(self.quantities),
            })

    async def _prune_quantities(self, live_phrases: set[str]) -> None:
        """Drop stored quantities for items no longer on the list."""
        stale = set(self.quantities) - live_phrases
        if not stale:
            return
        for phrase in stale:
            del self.quantities[phrase]
        await self._qty_store.async_save(self.quantities)

    def each_grams(self, phrase: str) -> float | None:
        """Estimated grams per item when a loose product is bought by count."""
        return getattr(self, "buy_each", {}).get(phrase)

    def line_total(self, phrase: str, item: dict[str, Any] | None) -> float | None:
        """What one list line costs at one chain (weight- and quantity-aware).

        A loose (per-kg) product bought by count is an estimate: count ×
        estimated weight each × price per kg — the store charges the actual
        weight at packing.
        """
        if not item:
            return None
        each_g = self.each_grams(phrase)
        price = item.get("price_nzd")
        if item.get("by_weight") and each_g and isinstance(price, (int, float)):
            count = max(1, math.ceil(self.quantity_for(phrase)))
            return round(price * count * each_g / 1000, 2)
        return line_cost(
            item.get("price_nzd"),
            bool(item.get("by_weight")),
            parse_request(phrase),
            self.quantity_for(phrase),
        )

    def _compute_basket_totals(self, prices: dict[str, Any]) -> dict[str, float]:
        """Sum per-chain line totals across all items that have a price."""
        totals: dict[str, float] = {}
        for phrase, chain_data in prices.items():
            for chain, item in chain_data.items():
                cost = self.line_total(phrase, item)
                if cost is not None:
                    totals[chain] = round(totals.get(chain, 0.0) + cost, 2)
        return totals

    # ------------------------------------------------------------------
    # Splitting the shop across stores
    # ------------------------------------------------------------------

    def _buyable(self, phrase: str, chain: str) -> float | None:
        """Line total at `chain` if the item can go in that trolley, else None."""
        item = ((self.data or {}).get("prices", {}).get(phrase) or {}).get(chain)
        if not item or item.get("in_stock") is False:
            return None
        return self.line_total(phrase, item)

    def assigned_store(self, phrase: str) -> str | None:
        """The store this item goes in: your pick if it's buyable there,
        otherwise the cheapest store that has it."""
        choice = self.store_choice.get(phrase)
        if choice and self._buyable(phrase, choice) is not None:
            return choice
        options = {
            c: cost
            for c in self.active_chains
            if (cost := self._buyable(phrase, c)) is not None
        }
        return min(options, key=options.get) if options else None

    def split_plan(self) -> dict[str, Any]:
        """Per-store groups for a split shop, and what it saves."""
        prices = (self.data or {}).get("prices", {})
        stores: dict[str, dict[str, Any]] = {}
        unassigned: list[str] = []
        for phrase in prices:
            chain = self.assigned_store(phrase)
            if chain is None:
                unassigned.append(phrase)
                continue
            group = stores.setdefault(chain, {"items": [], "total": 0.0})
            group["items"].append(phrase)
            group["total"] = round(group["total"] + (self._buyable(phrase, chain) or 0), 2)
        split_total = round(sum(g["total"] for g in stores.values()), 2)
        # Cheapest single store that has every item, for comparison.
        single: dict[str, float] = {}
        for chain in self.active_chains:
            costs = [self._buyable(p, chain) for p in prices]
            if prices and all(c is not None for c in costs):
                single[chain] = round(sum(costs), 2)  # type: ignore[arg-type]
        best_single = min(single, key=single.get) if single else None
        return {
            "stores": stores,
            "unassigned": unassigned,
            "split_total": split_total,
            "best_single": best_single,
            "best_single_total": single.get(best_single) if best_single else None,
            "saving": (
                round(single[best_single] - split_total, 2) if best_single else None
            ),
            "carted": {c: list(p) for c, p in self.carted.items()},
            "trolleys": {
                c: self._trolley_view(c, stores.get(c, {}).get("items", []))
                for c in self.active_chains
            },
        }

    async def async_assign_store(self, phrase: str, chain: str | None) -> None:
        """Send an item to a particular store's trolley (None = cheapest)."""
        if chain:
            self.store_choice[phrase] = chain
        else:
            self.store_choice.pop(phrase, None)
        await self._choice_store.async_save(self.store_choice)
        if self.buy_each.pop(phrase, None) is not None:
            await self._each_store.async_save(self.buy_each)
        if self.data:
            self.async_set_updated_data(dict(self.data))

    async def async_mark_carted(self, chain: str, phrases: list[str]) -> None:
        from homeassistant.util import dt as dt_util

        stamp = dt_util.now().isoformat()
        bucket = self.carted.setdefault(chain, {})
        for phrase in phrases:
            bucket[phrase] = stamp
        await self._carted_store.async_save(self.carted)
        if self.data:
            self.async_set_updated_data(dict(self.data))

    def wanted_amount(self, phrase: str, chain: str) -> tuple[float, bool]:
        """(amount, by_weight) to have in the trolley for one list line.

        Per-kg lines want kg: the weight you typed × quantity ("drumsticks
        1.7kg" → 1.7). Everything else wants whole units.
        """
        item = ((self.data or {}).get("prices", {}).get(phrase) or {}).get(chain) or {}
        qty = self.quantity_for(phrase)
        if item.get("by_weight") and self.each_grams(phrase):
            # Bought by count ("7 potatoes"): whole units, not kg.
            return (float(max(1, math.ceil(qty))), False)
        if item.get("by_weight"):
            kg = parse_request(phrase).weight_kg
            return (round((kg or 1) * qty, 3), True)
        return (float(max(1, math.ceil(qty))), False)

    def trolley_lines(self, chain: str, phrases: list[str]) -> list[dict[str, Any]]:
        data = self.data or {}
        lines = []
        for phrase in phrases:
            res = (data.get("resolved", {}).get(phrase) or {}).get(chain)
            priced = (data.get("prices", {}).get(phrase) or {}).get(chain)
            if not res or not res.get("product_id"):
                continue
            wanted, by_weight = self.wanted_amount(phrase, chain)
            lines.append({
                "phrase": phrase,
                "product_id": res["product_id"],
                "wanted": wanted,
                "by_weight": by_weight,
                "in_stock": (priced or {}).get("in_stock", True),
            })
        return lines

    async def async_check_trolleys(self, chains: list[str] | None = None) -> None:
        """Read each store's online trolley so the card can show what's in it."""
        from homeassistant.util import dt as dt_util

        clients = self._live_clients()
        for chain in chains or list(clients):
            client = clients.get(chain)
            if client is None:
                continue
            try:
                lines = await client.cart_lines()
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Couldn't read the %s trolley: %s", chain, err)
                self.trolleys[chain] = {
                    **self.trolleys.get(chain, {}), "error": str(err),
                }
                continue
            self.trolleys[chain] = {"lines": lines, "checked_at": dt_util.now().isoformat()}
        if self.data:
            self.async_set_updated_data(dict(self.data))

    def _trolley_view(self, chain: str, phrases: list[str]) -> dict[str, Any] | None:
        """What's already in a store's trolley, by list item, plus extras."""
        trolley = self.trolleys.get(chain)
        if not trolley or "lines" not in trolley:
            return {"error": trolley["error"]} if trolley and trolley.get("error") else None
        lines: dict[str, dict[str, Any]] = trolley["lines"]
        resolved = (self.data or {}).get("resolved", {})
        listed: dict[str, str] = {}
        for phrase in resolved:
            pid = ((resolved.get(phrase) or {}).get(chain) or {}).get("product_id")
            if pid:
                listed[str(pid)] = phrase
        by_phrase = {
            phrase: lines[pid]["quantity"]
            for pid, phrase in listed.items()
            if pid in lines and phrase in phrases
        }
        extras = [
            {"product_id": pid, "name": line.get("name") or pid,
             "quantity": line.get("quantity")}
            for pid, line in lines.items()
            if pid not in listed
        ]
        return {
            "by_phrase": by_phrase,
            "extras": extras,
            "count": len(lines),
            "checked_at": trolley.get("checked_at"),
        }

    async def _prune_store_choice(self, live_phrases: set[str]) -> None:
        stale = set(self.store_choice) - live_phrases
        for phrase in stale:
            del self.store_choice[phrase]
        if stale:
            await self._choice_store.async_save(self.store_choice)
        pruned = False
        for bucket in self.carted.values():
            for phrase in set(bucket) - live_phrases:
                del bucket[phrase]
                pruned = True
        if pruned:
            await self._carted_store.async_save(self.carted)

    # ------------------------------------------------------------------
    # Product picker
    # ------------------------------------------------------------------

    async def async_find_options(self, phrase: str) -> dict[str, Any]:
        """Search every live chain for `phrase` and publish the shortlist."""
        options = await self.resolver.find_options(phrase, self._live_clients())
        if self.data:
            self.async_set_updated_data({
                **self.data,
                "shortlists": _copy_shortlists(self.resolver.shortlists),
            })
        return options

    def _snapshot(self) -> dict[str, Any]:
        return {
            "resolutions": {
                p: [row, at] for p, (row, at) in self._resolution_cache.items()
            },
            "data": self.data or {},
        }

    # ------------------------------------------------------------------
    # The list
    # ------------------------------------------------------------------

    def _find_item(self, text: str) -> str | None:
        key = " ".join(text.split()).lower()
        return next((i for i in self.items if i.lower() == key), None)

    async def _append_item(self, text: str) -> str:
        """Add to the list (or return the existing entry if it's already on it)."""
        phrase = " ".join(text.split())
        existing = self._find_item(phrase)
        if existing:
            return existing
        self.items.append(phrase)
        await self._list_store.async_save({"items": self.items})
        return phrase

    async def async_add_item(self, text: str, quantity: float | None = None) -> str:
        """Add an item; adding one that's already there adds one more of it."""
        existing = self._find_item(text)
        phrase = await self._append_item(text)
        if quantity:
            await self.async_set_quantity(phrase, quantity)
        elif existing:
            await self.async_set_quantity(phrase, self.quantity_for(phrase) + 1)
        await self.async_request_refresh()
        return phrase

    async def async_remove_item(self, text: str) -> None:
        """Take an item off the list and forget everything kept for it."""
        phrase = self._find_item(text)
        if phrase is None:
            return
        self.items.remove(phrase)
        await self._list_store.async_save({"items": self.items})
        self.quantities.pop(phrase, None)
        await self._qty_store.async_save(self.quantities)
        self.store_choice.pop(phrase, None)
        await self._choice_store.async_save(self.store_choice)
        if self.buy_each.pop(phrase, None) is not None:
            await self._each_store.async_save(self.buy_each)
        for bucket in self.carted.values():
            bucket.pop(phrase, None)
        await self._carted_store.async_save(self.carted)
        self.forget_resolution(phrase)
        self.resolver.prune_shortlists(set(self.items))
        self._drop_from_data({phrase})

    async def async_set_buy_mode(
        self, phrase: str, mode: str, each_grams: float | None = None
    ) -> None:
        """Buy a loose product by weight (kg) or by count (each).

        By count, `each_grams` is the estimated weight of one item, used only
        for the price estimate; the trolley gets a whole-unit quantity.
        """
        item = self._find_item(phrase) or phrase
        if mode == "each":
            self.buy_each[item] = float(each_grams or self.buy_each.get(item) or DEFAULT_EACH_GRAMS)
        else:
            self.buy_each.pop(item, None)
        await self._each_store.async_save(self.buy_each)
        if self.data:
            data = dict(self.data)
            data["basket_totals"] = self._compute_basket_totals(data.get("prices", {}))
            self.async_set_updated_data(data)

    async def async_clear_list(self) -> None:
        for phrase in list(self.items):
            await self.async_remove_item(phrase)

    def _drop_from_data(self, phrases: set[str]) -> None:
        """Remove items from the published data now, without a network refresh."""
        if not self.data:
            return
        data = dict(self.data)
        for key in ("prices", "resolved", "shortlists"):
            if isinstance(data.get(key), dict):
                data[key] = {p: v for p, v in data[key].items() if p not in phrases}
        data["basket_totals"] = self._compute_basket_totals(data.get("prices", {}))
        self.async_set_updated_data(data)
        self._snapshot_store.async_delay_save(self._snapshot, 5)

    async def _import_shopping_list(self) -> list[str]:
        """One-off import of Home Assistant's shopping list (pending items)."""
        if self.hass.states.get("todo.shopping_list") is None:
            return []
        try:
            result = await self.hass.services.async_call(
                "todo", "get_items",
                {"entity_id": "todo.shopping_list", "status": "needs_action"},
                blocking=True, return_response=True,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Couldn't import the shopping list: %s", err)
            return []
        rows = (result or {}).get("todo.shopping_list", {}).get("items", [])
        items: list[str] = []
        for row in rows:
            text = " ".join(str(row.get("summary") or "").split())
            if text and text.lower() not in {i.lower() for i in items}:
                items.append(text)
        _LOGGER.info("Imported %d items from the shopping list (one-off)", len(items))
        return items

    def _apply_offers(self, prices: dict[str, Any]) -> None:
        """Use the account's offer price (Club Deals) when it beats the row's."""
        for per_chain in prices.values():
            for chain, row in per_chain.items():
                if not row:
                    continue
                offer = self._offers.get(chain, {}).get(str(row.get("product_id")))
                price = row.get("price_nzd")
                if not offer or not isinstance(price, (int, float)) or offer[0] >= price:
                    continue
                row["was_price_nzd"] = row.get("was_price_nzd") or offer[1] or price
                row["price_nzd"] = offer[0]
                row["deal"] = row.get("deal") or "club"
                up = row.get("unit_price")
                if isinstance(up, (int, float)) and price:
                    row["unit_price"] = round(up * offer[0] / price, 2)

    def forget_resolution(self, phrase: str | None = None) -> None:
        """Make the next refresh re-match one phrase (or everything)."""
        if phrase is None:
            self._resolution_cache.clear()
        else:
            self._resolution_cache.pop(phrase, None)

    async def async_set_store_availability(
        self, phrase: str, chain: str, available: bool
    ) -> None:
        """Mark an item as not bought at a store (or undo that)."""
        self.forget_resolution(phrase)
        if available:
            if self.resolver.alias_for(phrase, chain) == NOT_AT_STORE:
                self.resolver.unpin_alias(phrase, chain)
        else:
            self.resolver.pin_alias(phrase, chain, NOT_AT_STORE)
        await self.resolver.async_save_aliases(self.hass)
        await self.async_request_refresh()

    async def async_search_products(self, query: str) -> dict[str, Any]:
        return await self.resolver.search_products(query, self._live_clients())

    async def async_add_product(
        self,
        chain: str,
        product_id: str,
        name: str,
        quantity: float = 1,
        found_at: list[str] | None = None,
    ) -> str:
        """Put a specific product on the shopping list, already locked in.

        The list item is the product's full name (brand, name, size), so the
        other chains match it like-for-like by size; PAK'nSAVE/New World share
        the product ID and get the same pin.
        """
        phrase = await self._append_item(name)
        if quantity and quantity != 1:
            self.quantities[phrase] = quantity
            await self._qty_store.async_save(self.quantities)
        self.forget_resolution(phrase)
        if found_at is not None:
            # Lock it exactly where the search found it, and mark every other
            # store "not here" so nothing gets guessed for them.
            for store in self.active_chains:
                if store in found_at:
                    self.resolver.pin_alias(phrase, store, product_id)
                elif not self.resolver.has_alias(phrase, store):
                    self.resolver.pin_alias(phrase, store, NOT_AT_STORE)
            await self.resolver.async_save_aliases(self.hass)
            await self.async_request_refresh()
        else:
            await self.async_select_product(phrase, chain, product_id)
        return phrase

    async def async_select_product(
        self, phrase: str, chain: str, product_id: str
    ) -> None:
        """Lock `phrase` to one product on one chain and re-price.

        PAK'nSAVE and New World share product IDs, so a pick on one also locks
        the other — unless the user already chose something there. If the
        other store doesn't stock it, that store shows "not stocked" rather
        than guessing a different product.
        """
        self.forget_resolution(phrase)
        self.resolver.pin_alias(phrase, chain, product_id)
        if chain in FOODSTUFFS_CHAINS:
            for other in FOODSTUFFS_CHAINS - {chain}:
                if other in self.active_chains and not self.resolver.has_alias(
                    phrase, other
                ):
                    self.resolver.pin_alias(phrase, other, product_id)
        await self.resolver.async_save_aliases(self.hass)
        await self.async_request_refresh()

    async def async_clear_selection(self, phrase: str, chain: str | None) -> None:
        """Forget a locked product so matching runs again."""
        self.forget_resolution(phrase)
        self.resolver.unpin_alias(phrase, chain)
        await self.resolver.async_save_aliases(self.hass)
        await self.async_request_refresh()


def _copy_shortlists(
    shortlists: dict[str, dict[str, list[dict[str, Any]]]],
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    return {p: {c: list(opts) for c, opts in per.items()} for p, per in shortlists.items()}


def _price_row(
    phrase: str,
    chain: str,
    product_id: str,
    product: dict[str, Any],
    price: float | None,
    resolution: dict[str, Any],
) -> dict[str, Any]:
    """One priced line: what was matched, its size and unit price, and a link."""
    info = describe(
        {**product, "id": product_id, "price_nzd": price}, chain, parse_request(phrase)
    )
    return {
        "product_id": product_id,
        "name": info["name"],
        "size": info["size"],
        "price_nzd": price,
        "unit_price": info["unit_price"],
        "unit": info["unit"],
        "by_weight": info["by_weight"],
        "size_match": info["size_match"],
        "url": info["url"],
        "was_price_nzd": product.get("was_price_nzd") or product.get("was_price"),
        "deal": product.get("deal") or ("special" if product.get("was_price") else None),
        "in_stock": product.get("in_stock", True),
        "confidence": resolution.get("confidence"),
        "reason": resolution.get("reason"),
    }
