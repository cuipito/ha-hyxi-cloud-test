# Dynamic electricity prices in the Energy Manager

The Energy Manager can read a dynamic (hourly or quarter-hourly) electricity
contract's prices for the energy planner ([ai-planner.md](ai-planner.md)),
which plans the battery, the car and the heat pump with them. This page
lists the Dutch suppliers with dynamic contracts, how each publishes its
prices, which Home Assistant integration reads them, and how the Energy
Manager uses them.

Research date: 7 December 2026. Supplier offers, Enever's codes and
integrations change; `custom_components/hyxi_cloud_dev/tariff.py` holds the
catalogue the options flow offers.

## How Dutch dynamic prices reach customers

Every Dutch dynamic contract is built the same way:

```text
all-in price = (EPEX day-ahead price + supplier markup + energy tax) × (1 + VAT)
```

- The **day-ahead price** for the NL bidding zone is set on the EPEX/Nord Pool
  day-ahead auction around 12:45 CET for the next day. Since October 2025 the
  market runs in 15-minute slots; some suppliers bill per quarter hour, others
  average to hourly prices.
- The **markup** ("inkoopvergoeding", "opslag") is per supplier, roughly
  €0.01 to €0.025 per kWh, plus a fixed monthly fee.
- **Energy tax** and **VAT** are set by the government.
- **Feed-in** (teruglevering): until the end of 2026 net metering
  (salderingsregeling) settles feed-in against import. From 1 January 2027 it
  ends and suppliers pay their own feed-in price, usually the day-ahead price
  minus a fee, and some charge a feed-in cost.

Suppliers show the prices in their app and website, usually from 13:00 to
15:00 for the next day. None of them offers customers a documented public
API except Tibber (GraphQL API with a personal token). Frank Energie,
EnergyZero and easyEnergy have public endpoints that their community and core
integrations use without a login. [Enever.nl](https://enever.nl/prijzenfeeds/)
publishes the all-in prices of almost every supplier in one JSON feed with a
free token (250 requests a month).

## Suppliers

"Enever" is the supplier's code in Enever's feed (price field `prijs<code>`),
as the [Enever integration](https://github.com/MvRens/ha-enever) lists them.

| Supplier | Quarter-hour prices | Home Assistant integration | Enever | Other ways |
|---|---|---|---|---|
| ANWB Energie | No | EnergyZero (core; ANWB is a virtual integration of it) | ANWB | EnergyZero public API |
| Budget Energie | Not stated | – | BE | – |
| Coolblue Energie | Yes | – | CB | – |
| DELTA Energie | No | – | – | App |
| easyEnergy | Yes | easyEnergy (core) | EE | easyEnergy public API |
| Eneco | No | – | EN | App |
| Energiedirect | Not stated | – | ED | Regelneef app |
| Energiek | Yes | – | EG | – |
| Energie VanOns | No | EnergyZero (core, virtual) | EVO | EnergyZero public API |
| EnergyZero | Yes | EnergyZero (core) | EZ | Public API, no key |
| ENGIE | No | – | – | App |
| Essent | No | Essent (core, since 2025.12, no login) | ES | – |
| Frank Energie | Yes | Frank Energie (HACS) | FR | Public GraphQL API |
| Greenchoice | Yes | – | – | App |
| GroeneStroomLokaal | No | – | GSL | – |
| Hegg Energy | Not stated | – | HE | – |
| Innova Energie | No | – | IN | – |
| Mijndomein Energie | Not stated | EnergyZero (core, virtual) | MDE | EnergyZero public API |
| NextEnergy | Yes | – | NE | App |
| Oxxio | No | – | – | – |
| Powerpeers | Yes | – | – | – |
| Pure Energie | Not stated | – | PE | – |
| Quatt | Not stated | – | QU | – |
| SamSam | Not stated | – | SS | – |
| Tibber | Yes | Tibber (core, token; `tibber.get_prices`) | TI | GraphQL API with token |
| Vandebron | No | – | VDB | App |
| Vattenfall | No | – | VF | App |
| Vrij op naam | Not stated | – | VON | – |
| Wout Energie | Not stated | – | WE | – |
| ZonderGas | Not stated | EnergyZero (core, virtual) | – | EnergyZero public API |
| Zonneplan | Yes | Zonneplan (core, since 2026.10, email code) and Zonneplan ONE (HACS) | ZP | – |
| Zonopnaam | No | – | – | Monthly PDF only |

Supplier-independent sources, for any supplier with the user's markup on top:

| Source | Integration | Key | Notes |
|---|---|---|---|
| Nord Pool | Nord Pool (core) | none | `nordpool.get_prices_for_date`, EUR/MWh |
| ENTSO-E Transparency | ENTSO-e (HACS) | security token | any bidding zone |
| EPEX Spot / Energy-Charts | EPEX Spot (HACS) | none for Energy-Charts | surcharge and VAT settings |
| EnergyZero public prices | – | none | NL market price, used by the "day-ahead" source |
| Enever | Enever (HACS) | free token | all suppliers' all-in prices |

## Configuring prices

In the integration's options, the Energy Manager page has **Energy Supplier
(dynamic prices)**. Leave it at "No dynamic prices" for a fixed contract.
After picking a supplier, a menu offers the price sources that work for it,
the recommended one first:

1. **Price sensor of an installed integration.** The page names the
   integration(s) that publish this supplier's prices with a link, and warns
   that it must be installed and set up first. The user then picks its current
   price sensor. The Energy Manager reads a price list from the sensor's
   attributes (Frank Energie `prices`, ENTSO-e `prices`, EPEX Spot `data`,
   Enever `prices_today`/`prices_tomorrow`, Zonneplan ONE `forecast`, and other
   lists of start/price entries), or calls the integration's price action for
   EnergyZero, easyEnergy, Nord Pool and Tibber. Units in ct/kWh or EUR/MWh
   are converted. A sensor without a list gives at least the current price.
   With the Enever integration installed, its sensor for the chosen supplier
   is suggested.
2. **Enever price feed**, for suppliers Enever lists: asks for the Enever
   token. Prices are all-in. The Energy Manager asks for today's prices once a
   day and tomorrow's from 13:00, retrying at most hourly, about three
   requests a day.
3. **Day-ahead market price from EnergyZero**: no key. Market prices
   excluding VAT; the next page adds markup, energy tax and VAT.
4. **Day-ahead market price from ENTSO-E**: asks for the security token and
   the bidding zone's EIC code (suggested: `10YNL----------L`), so it works
   outside the Netherlands too.

The last page sets the price components and the battery trading choices:
markup, energy tax and VAT (0 for sources that are already all-in), the
feed-in formula or a feed-in price sensor, the battery's round-trip efficiency
(default 85%) and wear cost per kWh (default 0.03 EUR), and two switches that
are **off by default**: charging from the grid in cheap hours, and selling
battery energy to the grid. Nothing about the supplier, country, VAT or
feed-in is hardcoded.

### Import and feed-in prices

The import price is the source's price with your costs on top. The feed-in
price is worked out separately:

- **Net metering until** (optional date): before this local midnight a kWh
  fed in is worth the import price, because net metering cancels it against
  a kWh bought. For a Dutch supplier the page suggests 1 January 2027, when
  the Netherlands ends net metering; leave it empty where it doesn't apply.
- From then on: **bare market price × feed-in share + feed-in adjustment**.
  The share defaults to 100%; the adjustment is negative for a feed-in fee.
- A **feed-in price sensor** replaces all of this when you pick one.

Where the bare market price comes from:

| Source | Market price |
|---|---|
| Enever feed | The feed's own market price (`prijs`, "Beursprijs") next to the supplier's all-in price |
| Enever integration sensor | The integration's Beursprijs sensor of the same Enever entry, when it is enabled |
| Nord Pool, ENTSO-e or EPEX Spot integration sensor | The sensor's own price |
| EnergyZero or ENTSO-E day-ahead | The source price, before your costs |
| Any other integration sensor | The source price itself: pick a feed-in price sensor if that's not right |

The Feed-in Price entity's `basis` attribute says which applies now
(`net_metering`, `market`, `source` or `entity`), with `market_basis`,
`factor_pct`, `adjust` and `net_metering_until`.

## What the Energy Manager does with the prices

Three entities appear on the Energy Manager device:

- **Electricity Price** (EUR/kWh): the all-in import price now, with the
  coming prices (`prices`) and today's minimum, maximum and average.
- **Feed-in Price** (EUR/kWh): the feed-in price now and coming.

Both carry a `status` attribute that says why the price is unknown:
`waiting` (a fetch is running), `no_prices` (the source has no price for
now, for instance no list for this supplier), `fetch_failed`,
`invalid_token`, `token_limit_reached` (Enever's monthly limit),
`price_entity_missing` or `price_entity_unavailable` (the chosen price
sensor), or `ok`.

The energy planner ([ai-planner.md](ai-planner.md)) plans with these prices,
the round-trip efficiency and the wear cost, and explains per hour why it
charges from the grid, holds the battery for a dearer hour or sells, with
the cheapest and dearest hours of the plan.
