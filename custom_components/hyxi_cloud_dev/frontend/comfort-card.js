/*
 * HYXI Energy Manager: Comfort & cost card.
 *
 * Draws the coming hours' prices from the Energy Manager's "Comfort and cost
 * preview" sensor, marks the hours in which the heat pump heats to the target
 * (or the car may charge from the grid), and holds the slider. Dragging the
 * slider only previews: the preview sensor already holds what every slider
 * position does, so nothing is worked out here. Letting go saves the setting.
 *
 *   type: custom:hyxi-dev-comfort-card
 *   entity: sensor.<energy manager>_comfort_and_cost_preview
 *   show: heat_pump      # optional: plan, heat_pump, ev or battery, else all with tabs
 *   title: Comfort & cost  # optional
 *
 * The same file defines the sidebar's Energy Manager page (PANEL), which shows
 * the card for every preview sensor, so it is there without a dashboard.
 *
 * The battery tab has no slider: it shows the hours the battery charges from
 * the grid and sells to it, with the kWh, the cost and the earnings.
 *
 * The plan tab, there with the built-in planner, shows its joint plan hour by
 * hour: the battery, the car's charge and the heat pump with its setpoint
 * and the indoor temperature the house is planned to reach, what each hour
 * costs, and the plan's cost against not steering.
 */

const CARD = "hyxi-dev-comfort-card";
const PANEL = "hyxi-dev-energy-panel";
const BLUE = "#165EFF";
const MODES = ["plan", "heat_pump", "ev", "battery"];

const TEXT = {
  en: {
    title: "Comfort & cost",
    heat_pump: "Heat pump",
    ev: "EV charger",
    comfort_first: "Comfort first",
    cost_first: "Cost first",
    balanced: "Balanced",
    leans_comfort: "Leans to comfort",
    leans_cost: "Leans to cost",
    solar_only: "Solar only",
    charge_now: "Charge now",
    heats: "Heats to target",
    of_hours: "of {n} h",
    may_cool: "May cool to",
    up_to: "Costs up to",
    grid_power: "Grid power",
    per_hour: "Per hour",
    max_hour: "Dearest hour",
    average_price: "at the average price",
    at_most: "at most",
    unit: "€/kWh",
    none: "None",
    surplus: "Solar surplus only",
    heat_hour: "Heats to target",
    floor_hour: "Keeps the floor",
    grid_hour: "May charge from the grid",
    surplus_hour: "Solar surplus only",
    changes: "Changes",
    limit: "limit",
    now: "now",
    saved: "Saved",
    preview: "Preview",
    target: "Target",
    minimum: "Minimum",
    floor: "Floor",
    band: "Cheap hours heat to {target}; the other hours may cool to {floor}.",
    heat_note: "Hours with a solar surplus also heat to the target as they come.",
    ev_note: "The charge level doesn't follow the price: the same grid power every hour, on top of the solar surplus.",
    no_prices: "No prices for the coming hours yet.",
    missing: "Entity {entity} not found.",
    nothing: "No heat pump or EV charger to show.",
    panel: "Energy Manager",
    expected_cost: "Expected cost",
    guessed_kwh: "≈ {kwh} kWh, from its history",
    modelled_kwh: "≈ {kwh} kWh in {n} h",
    model_note: "Use estimated from the last {hours} h: about {base} W plus {slope} W per °C the house is warmer than outside (fit {r2}), with the {source}.",
    model_note_cop: "Use estimated from the last {hours} h: the house needs about {slope} W of heat per °C it is warmer than outside (fit {r2}), and the heat pump's COP is about {cop0} at 0 °C and {cop7} at 7 °C, with the {source}.",
    forecast: "weather forecast",
    outdoor_now: "outdoor temperature now",
    rated_kwh: "{kwh} kWh at rated power",
    guessed_use: "Guessed use",
    best_start: "Best start",
    until: "until {end}",
    charge_cost: "Charge cost",
    charge_for: "Charge for",
    avg: "avg {price}",
    best_window: "Cheapest hours",
    best_note: "Best start is the cheapest run of hours at the charger's top power; the Energy Manager doesn't start the charger at that time by itself yet.",
    panel_empty: "Nothing to show yet: the Energy Manager needs prices.",
    battery: "Battery",
    without_steering: "Without steering",
    this_setting: "This setting",
    charge_now_cost: "Charging now",
    best_start_cost: "Best start",
    you_save: "You save",
    same_cost: "No saving",
    from_grid: "From the grid",
    to_grid: "To the grid",
    net: "Net",
    costs: "costs {amount}",
    earns: "earns {amount}",
    net_sub: "earned − paid",
    charge_hour: "Charges from the grid",
    export_hour: "Sells to the grid",
    idle_hour: "Neither",
    charge_row: "Charge",
    export_row: "Sell",
    no_battery_hours: "No grid charging or selling expected in the coming hours.",
    source_plan: "From the plan, which the Energy Manager follows.",
    source_preview: "From the plan. Only a preview: turn on Follow plan to let the Energy Manager charge and sell.",
    source_none: "Turn on the energy planner in the Energy Manager's options to plan when the battery charges and sells.",
    grid_charge_off: "Charging from the grid is off in the price settings.",
    export_off: "Selling to the grid is off in the price settings.",
    saving_note_hp: "Without steering, the thermostat holds {target} every hour.",
    saving_note_ev: "Charging now: the same hours straight away, at the charger's top power.",
    car: "Car",
    car_needs: "needs {kwh} kWh to {target}%",
    car_full: "at its {target}% target",
    car_note: "The car's charge is worked out from its {capacity} kWh battery up to the EV target charge level ({target}%), with about 10% charging losses, spread evenly over the hours.",
    car_no_fit: "It doesn't fit in the coming hours at the charger's top power.",
    ready_by: "Ready by",
    ready_toggle: "Charge by ready time ({time})",
    ready_unplugged: "no car connected",
    ready_no_car: "car's charge level unknown",
    ready_now: "charging now to make it",
    ready_on_track: "on track · {n} h charging",
    ready_short: "{kwh} kWh short",
    ready_hour: "Charging hour",
    ready_planned: "planned with the battery and heat pump",
    ready_note_prices: "Charge by ready time is on: the car charges at full power in the cheapest hours before the ready time until it reaches its target, and on solar surplus in the others. Hours without a price yet count at the average price. If the time left gets short, it charges straight away.",
    ready_note_plan: "Charge by ready time is on: the built-in planner places the car's charge before the ready time, together with the battery and heat pump. If the time left gets short, it charges straight away.",
    ready_note_off: "Turn on Charge by ready time to have the car at its target by a set hour, charged in the cheapest hours.",
    plan: "Plan",
    plan_cost: "Plan cost",
    plan_hours: "{n} h ahead",
    plan_car: "Car",
    plan_car_sub: "planned",
    plan_car_short: "{kwh} kWh short",
    plan_this: "This plan",
    plan_time: "Time",
    plan_price: "Price",
    plan_battery: "Battery",
    plan_heat: "Heat pump",
    plan_solar: "Solar",
    plan_house: "House",
    plan_cost_col: "Cost",
    plan_follow: "The Energy Manager follows this plan.",
    plan_not_followed: "Only a preview: turn on Follow plan to let the Energy Manager carry it out.",
    plan_why: "Why",
    plan_ai_summary: "AI summary",
    r_grid_charge: "charges from the grid at {price}, up to {later_price} later",
    r_grid_charge_any: "charges from the grid at {price}",
    r_solar_charge: "stores the solar surplus",
    r_sell: "sells at {price}; power costs {later_price} at {later}",
    r_sell_any: "sells at {price}",
    r_hold: "keeps its charge for {later} ({later_price})",
    r_cover: "covers the house instead of buying at {price}",
    r_car_cheap: "car charges in a cheap hour before {later}",
    r_car_cheap_any: "car charges in a cheap hour",
    r_car_solar: "car charges on solar",
    r_preheat: "preheats to {setpoint}",
    r_preheat_any: "preheats",
    r_let_cool: "may cool to {setpoint}: power costs {price}",
    r_let_cool_any: "heats less: power costs {price}",
    ov_cost: "Expected cost {cost}, {saving} less than without steering.",
    ov_prices: "Cheapest power at {cheapest} ({cheapest_price}), dearest at {dearest} ({dearest_price}).",
    ov_charge: "The battery charges {kwh} kWh from the grid at {price} on average.",
    ov_sell: "It sells {kwh} kWh at {price} on average.",
    ov_car: "The car gets {kwh} kWh.",
    ov_heat: "The heat pump preheats in {preheat} h and lets the house cool in {cool} h.",
    wish_label: "Wish for the planner",
    wish_placeholder: "For example: car 80% full by 7:30 tomorrow",
    wish_send: "Send",
    wish_busy: "Asking the AI helper…",
    wish_nothing: "Nothing changed.",
    plan_note: "The built-in planner plans the battery, the car and the heat pump together every 15 minutes, using the house as a heat battery: heat stored in cheap hours spends itself in the dear ones.",
    b_charge: "charge",
    b_discharge: "discharge",
    b_self_consume: "self-use",
    b_hold: "hold",
    h_off: "rest",
    h_eco: "eco",
    h_normal: "target",
    h_preheat: "preheat",
  },
  nl: {
    title: "Comfort & kosten",
    heat_pump: "Warmtepomp",
    ev: "Laadpaal",
    comfort_first: "Comfort eerst",
    cost_first: "Kosten eerst",
    balanced: "In balans",
    leans_comfort: "Meer comfort",
    leans_cost: "Meer besparen",
    solar_only: "Alleen zon",
    charge_now: "Nu laden",
    heats: "Stookt naar doel",
    of_hours: "van {n} u",
    may_cool: "Mag afkoelen tot",
    up_to: "Kost hooguit",
    grid_power: "Vermogen van net",
    per_hour: "Per uur",
    max_hour: "Duurste uur",
    average_price: "bij de gemiddelde prijs",
    at_most: "hooguit",
    unit: "€/kWh",
    none: "Geen",
    surplus: "Alleen zonne-overschot",
    heat_hour: "Stookt naar doel",
    floor_hour: "Houdt de ondergrens",
    grid_hour: "Mag van het net laden",
    surplus_hour: "Alleen zonne-overschot",
    changes: "Verandert",
    limit: "grens",
    now: "nu",
    saved: "Opgeslagen",
    preview: "Voorbeeld",
    target: "Doel",
    minimum: "Minimum",
    floor: "Ondergrens",
    band: "Goedkope uren stoken naar {target}; de andere uren mag het afkoelen tot {floor}.",
    heat_note: "Uren met zonne-overschot stoken ook naar het doel, als ze komen.",
    ev_note: "Het laadniveau volgt de prijs niet: elk uur hetzelfde vermogen van het net, bovenop het zonne-overschot.",
    no_prices: "Nog geen prijzen voor de komende uren.",
    missing: "Entiteit {entity} niet gevonden.",
    nothing: "Geen warmtepomp of laadpaal om te tonen.",
    panel: "Energiebeheer",
    expected_cost: "Verwachte kosten",
    guessed_kwh: "≈ {kwh} kWh, uit de historie",
    modelled_kwh: "≈ {kwh} kWh in {n} u",
    model_note: "Verbruik geschat uit de laatste {hours} u: ongeveer {base} W plus {slope} W per °C dat het binnen warmer is dan buiten (fit {r2}), met de {source}.",
    model_note_cop: "Verbruik geschat uit de laatste {hours} u: het huis vraagt ongeveer {slope} W warmte per °C dat het binnen warmer is dan buiten (fit {r2}), en de COP van de warmtepomp is ongeveer {cop0} bij 0 °C en {cop7} bij 7 °C, met de {source}.",
    forecast: "weersverwachting",
    outdoor_now: "buitentemperatuur van nu",
    rated_kwh: "{kwh} kWh op vol vermogen",
    guessed_use: "Geschat verbruik",
    best_start: "Beste start",
    until: "tot {end}",
    charge_cost: "Laadkosten",
    charge_for: "Laden voor",
    avg: "gem. {price}",
    best_window: "Goedkoopste uren",
    best_note: "Beste start is het goedkoopste blok uren op het volle laadvermogen; het energiebeheer start de laadpaal nog niet zelf op dat moment.",
    panel_empty: "Nog niets te tonen: het energiebeheer heeft prijzen nodig.",
    battery: "Batterij",
    without_steering: "Zonder sturing",
    this_setting: "Deze stand",
    charge_now_cost: "Nu laden",
    best_start_cost: "Beste start",
    you_save: "Je bespaart",
    same_cost: "Geen besparing",
    from_grid: "Van het net",
    to_grid: "Naar het net",
    net: "Netto",
    costs: "kost {amount}",
    earns: "levert {amount} op",
    net_sub: "verdiend − betaald",
    charge_hour: "Laadt van het net",
    export_hour: "Verkoopt aan het net",
    idle_hour: "Geen van beide",
    charge_row: "Laden",
    export_row: "Verkopen",
    no_battery_hours: "Geen laden van of verkopen aan het net verwacht in de komende uren.",
    source_plan: "Uit het plan, dat het energiebeheer volgt.",
    source_preview: "Uit het plan. Alleen een voorbeeld: zet Plan volgen aan om het energiebeheer te laten laden en verkopen.",
    source_none: "Zet de energieplanner aan in de opties van het energiebeheer om te plannen wanneer de batterij laadt en verkoopt.",
    grid_charge_off: "Laden van het net staat uit in de prijsinstellingen.",
    export_off: "Verkopen aan het net staat uit in de prijsinstellingen.",
    saving_note_hp: "Zonder sturing houdt de thermostaat elk uur {target} aan.",
    saving_note_ev: "Nu laden: hetzelfde aantal uren meteen, op het volle laadvermogen.",
    car: "Auto",
    car_needs: "nog {kwh} kWh tot {target}%",
    car_full: "op het doel van {target}%",
    car_note: "De laadbeurt is berekend met de accu van {capacity} kWh tot het EV-doellaadniveau ({target}%), met ongeveer 10% laadverlies, gelijk verdeeld over de uren.",
    car_no_fit: "Op het volle laadvermogen past het niet in de komende uren.",
    ready_by: "Klaar om",
    ready_toggle: "Laden vóór klaar-tijd ({time})",
    ready_unplugged: "geen auto aangesloten",
    ready_no_car: "laadniveau van de auto onbekend",
    ready_now: "laadt nu om het te halen",
    ready_on_track: "op schema · {n} u laden",
    ready_short: "{kwh} kWh tekort",
    ready_hour: "Laaduur",
    ready_planned: "gepland samen met de accu en warmtepomp",
    ready_note_prices: "Laden vóór klaar-tijd staat aan: de auto laadt op vol vermogen in de goedkoopste uren vóór de klaar-tijd tot hij zijn doel haalt, en op zonne-overschot in de andere uren. Uren zonder prijs tellen met de gemiddelde prijs. Wordt de tijd krap, dan laadt hij meteen.",
    ready_note_plan: "Laden vóór klaar-tijd staat aan: de ingebouwde planner plant de laadbeurt vóór de klaar-tijd, samen met de accu en de warmtepomp. Wordt de tijd krap, dan laadt hij meteen.",
    ready_note_off: "Zet Laden vóór klaar-tijd aan om de auto op een vast uur op zijn doel te hebben, geladen in de goedkoopste uren.",
    plan: "Plan",
    plan_cost: "Kosten plan",
    plan_hours: "{n} uur vooruit",
    plan_car: "Auto",
    plan_car_sub: "gepland",
    plan_car_short: "{kwh} kWh tekort",
    plan_this: "Dit plan",
    plan_time: "Tijd",
    plan_price: "Prijs",
    plan_battery: "Batterij",
    plan_heat: "Warmtepomp",
    plan_solar: "Zon",
    plan_house: "Huis",
    plan_cost_col: "Kosten",
    plan_follow: "Het energiebeheer volgt dit plan.",
    plan_not_followed: "Alleen een voorbeeld: zet Plan volgen aan om het energiebeheer het te laten uitvoeren.",
    plan_why: "Waarom",
    plan_ai_summary: "AI-samenvatting",
    r_grid_charge: "laadt van het net voor {price}, later tot {later_price}",
    r_grid_charge_any: "laadt van het net voor {price}",
    r_solar_charge: "slaat het zonne-overschot op",
    r_sell: "verkoopt voor {price}; stroom kost {later_price} om {later}",
    r_sell_any: "verkoopt voor {price}",
    r_hold: "bewaart de lading voor {later} ({later_price})",
    r_cover: "dekt het huis in plaats van kopen voor {price}",
    r_car_cheap: "auto laadt in een goedkoop uur vóór {later}",
    r_car_cheap_any: "auto laadt in een goedkoop uur",
    r_car_solar: "auto laadt op zonnestroom",
    r_preheat: "verwarmt voor tot {setpoint}",
    r_preheat_any: "verwarmt voor",
    r_let_cool: "mag afkoelen tot {setpoint}: stroom kost {price}",
    r_let_cool_any: "verwarmt minder: stroom kost {price}",
    ov_cost: "Verwachte kosten {cost}, {saving} minder dan zonder sturing.",
    ov_prices: "Goedkoopste stroom om {cheapest} ({cheapest_price}), duurste om {dearest} ({dearest_price}).",
    ov_charge: "De batterij laadt {kwh} kWh van het net voor gemiddeld {price}.",
    ov_sell: "Ze verkoopt {kwh} kWh voor gemiddeld {price}.",
    ov_car: "De auto krijgt {kwh} kWh.",
    ov_heat: "De warmtepomp verwarmt {preheat} u voor en laat het huis {cool} u afkoelen.",
    wish_label: "Wens voor de planner",
    wish_placeholder: "Bijvoorbeeld: auto morgen om 7:30 80% vol",
    wish_send: "Versturen",
    wish_busy: "AI-hulp wordt gevraagd…",
    wish_nothing: "Niets veranderd.",
    plan_note: "De ingebouwde planner plant de batterij, de auto en de warmtepomp samen, elke 15 minuten, en gebruikt het huis als warmtebatterij: warmte die in goedkope uren is opgeslagen, wordt in de dure uren verbruikt.",
    b_charge: "laden",
    b_discharge: "ontladen",
    b_self_consume: "eigen gebruik",
    b_hold: "vasthouden",
    h_off: "rust",
    h_eco: "eco",
    h_normal: "doel",
    h_preheat: "voorverwarmen",
  },
};

const text = (hass, key) => {
  const lang = (hass && hass.locale && hass.locale.language) || "en";
  const table = TEXT[lang.split("-")[0]] || TEXT.en;
  return table[key] || TEXT.en[key];
};

const fill = (text, values) =>
  text.replace(/\{(\w+)\}/g, (_, key) => (key in values ? values[key] : ""));

const escape = (value) =>
  String(value).replace(
    /[&<>"']/g,
    (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]
  );

class HyxiComfortCard extends HTMLElement {
  static getStubConfig(hass) {
    const entity = Object.keys(hass.states).find(
      (id) => (hass.states[id].attributes || {}).card === CARD
    );
    return { entity: entity || "" };
  }

  setConfig(config) {
    if (!config || !config.entity) {
      throw new Error("entity is required");
    }
    this._config = config;
    this._mode = config.show || null;
    this._built = false;
  }

  getCardSize() {
    return 7;
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  // ── Data ──────────────────────────────────────────────────────────────

  _t(key, values) {
    return fill(text(this._hass, key), values || {});
  }

  _number(value, digits) {
    const lang = (this._hass && this._hass.locale && this._hass.locale.language) || "en";
    return Number(value).toLocaleString(lang, {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }

  _euro(value, digits = 2) {
    return `€\u00a0${this._number(value, digits)}`;
  }

  _section() {
    const attrs = this._stateObj.attributes;
    return attrs[this._mode];
  }

  _savedSetting(section) {
    const state = section.setting_entity && this._hass.states[section.setting_entity];
    const value = state ? Number(state.state) : NaN;
    return Number.isFinite(value) ? Math.round(value) : null;
  }

  // ── Rendering ─────────────────────────────────────────────────────────

  _render() {
    if (!this._config || !this._hass) return;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._stateObj = this._hass.states[this._config.entity];
    if (!this._stateObj) {
      this._message(this._t("missing", { entity: escape(this._config.entity) }));
      return;
    }
    const attrs = this._stateObj.attributes;
    const modes = MODES.filter(
      (mode) => attrs[mode] && (!this._config.show || this._config.show === mode)
    );
    if (!modes.length) {
      this._message(this._t("nothing"));
      return;
    }
    if (!modes.includes(this._mode)) {
      this._mode = modes[0];
      this._built = false;
    }
    if (!this._built || this._modes !== modes.join()) {
      this._modes = modes.join();
      this._build(modes);
    }
    this._update();
  }

  _message(text) {
    this._built = false;
    this.shadowRoot.innerHTML = `<style>${STYLE}</style>
      <ha-card><div class="message">${text}</div></ha-card>`;
  }

  _build(modes) {
    const title = escape(this._config.title || this._t("title"));
    const tabs =
      modes.length > 1
        ? `<div class="tabs">${modes
            .map(
              (mode) =>
                `<button class="tab" data-mode="${mode}">${this._t(mode)}</button>`
            )
            .join("")}</div>`
        : `<div class="tabs single">${this._t(modes[0])}</div>`;
    this.shadowRoot.innerHTML = `<style>${STYLE}</style>
      <ha-card>
        <div class="header">
          <div class="title">${title}</div>
          ${tabs}
        </div>
        <div class="body">
          <div class="tiles"></div>
          <div class="saving"></div>
          <div class="chart"></div>
          <div class="legend"></div>
          <div class="explain"></div>
          <div class="extra"></div>
          <div class="wish" hidden>
            <label class="wish-label"></label>
            <div class="wish-row"><textarea rows="2"></textarea><button class="wish-send"></button></div>
            <div class="wish-reply"></div>
          </div>
          <div class="band"></div>
          <div class="slider">
            <div class="mood"></div>
            <input type="range" min="0" max="10" step="1" />
            <div class="ends"><span class="left"></span><span class="right"></span></div>
            <div class="status"></div>
          </div>
          <div class="note"></div>
        </div>
      </ha-card>`;
    this.shadowRoot.querySelectorAll(".tab").forEach((tab) =>
      tab.addEventListener("click", () => {
        this._mode = tab.dataset.mode;
        this._previewSetting = null;
        this._update();
      })
    );
    this.shadowRoot.querySelector(".extra").addEventListener("click", (event) => {
      const chip = event.target.closest(".chip");
      if (!chip) return;
      if (chip.dataset.toggle) {
        this._hass.callService("switch", "toggle", { entity_id: chip.dataset.toggle });
        return;
      }
      this._evHours = Number(chip.dataset.hours);
      this._update();
    });
    const input = this.shadowRoot.querySelector("input");
    input.addEventListener("input", () => {
      this._previewSetting = Number(input.value);
      this._update();
    });
    input.addEventListener("change", () => this._save(Number(input.value)));
    const wish = this.shadowRoot.querySelector(".wish");
    wish.querySelector(".wish-label").textContent = this._t("wish_label");
    wish.querySelector("textarea").placeholder = this._t("wish_placeholder");
    wish.querySelector(".wish-send").textContent = this._t("wish_send");
    wish.querySelector(".wish-send").addEventListener("click", () => this._sendWish());
    this._built = true;
  }

  _save(value) {
    const section = this._section();
    if (!section || !section.setting_entity) return;
    this._hass.callService("number", "set_value", {
      entity_id: section.setting_entity,
      value,
    });
  }

  async _sendWish() {
    const wish = this.shadowRoot.querySelector(".wish");
    const area = wish.querySelector("textarea");
    const text = area.value.trim();
    const plan = this._stateObj.attributes.plan;
    if (!text || this._wishBusy || !plan) return;
    this._wishBusy = true;
    const reply = wish.querySelector(".wish-reply");
    reply.textContent = this._t("wish_busy");
    try {
      const data = { text };
      if (plan.wish_entry) data.config_entry_id = plan.wish_entry;
      const answer = await this._hass.connection.sendMessagePromise({
        type: "call_service",
        domain: "hyxi_cloud_dev",
        service: "energy_wish",
        service_data: data,
        return_response: true,
      });
      const result = (answer && answer.response) || {};
      reply.textContent = result.reply || this._t("wish_nothing");
      area.value = "";
    } catch (err) {
      reply.textContent = (err && err.message) || String(err);
    } finally {
      this._wishBusy = false;
    }
  }

  _update() {
    const root = this.shadowRoot;
    const section = this._section();
    root.querySelector(".wish").hidden = !(this._mode === "plan" && section.wishes);
    if (this._mode !== "plan") root.querySelector(".explain").innerHTML = "";
    root.querySelectorAll(".tab").forEach((tab) =>
      tab.classList.toggle("active", tab.dataset.mode === this._mode)
    );
    const hours = this._stateObj.attributes.hours || [];
    root.querySelector(".slider").hidden = this._mode === "battery" || this._mode === "plan";
    if (this._mode === "plan") {
      this._plan(root, section);
      return;
    }
    if (this._mode === "battery") {
      this._battery(root, section, hours);
      return;
    }
    const saved = this._savedSetting(section);
    const input = root.querySelector("input");
    if (this._previewSetting === null || this._previewSetting === undefined) {
      this._previewSetting = saved === null ? 5 : saved;
    }
    if (saved !== null && this._lastSaved !== saved && this._previewSetting === this._lastSaved) {
      // Saved elsewhere while not dragging: follow it.
      this._previewSetting = saved;
    }
    this._lastSaved = saved;
    input.value = String(this._previewSetting);
    const level = section.levels[this._previewSetting];
    const savedLevel = saved === null ? level : section.levels[saved];

    if (this._mode === "heat_pump") {
      this._heatPump(root, section, level, savedLevel, hours);
    } else {
      this._ev(root, section, level, savedLevel, hours);
    }
    const percent = this._previewSetting * 10;
    input.style.setProperty("--pos", `${percent}%`);
    root.querySelector(".status").innerHTML =
      saved === null
        ? ""
        : saved === this._previewSetting
          ? `${this._t("saved")}: <b>${saved}</b>`
          : `${this._t("saved")}: <b>${saved}</b> · ${this._t("preview")}: <b>${this._previewSetting}</b>`;
  }

  _heatPump(root, section, level, savedLevel, hours) {
    const comfortLow = section.comfort_end === "low";
    const comfort = comfortLow ? 10 - level.setting : level.setting;
    const mood =
      comfort >= 9
        ? this._t("comfort_first")
        : comfort <= 1
          ? this._t("cost_first")
          : comfort > 5
            ? this._t("leans_comfort")
            : comfort < 5
              ? this._t("leans_cost")
              : this._t("balanced");
    root.querySelector(".mood").textContent = `${level.setting} · ${mood}`;
    root.querySelector(".left").textContent = this._t(comfortLow ? "comfort_first" : "cost_first");
    root.querySelector(".right").textContent = this._t(comfortLow ? "cost_first" : "comfort_first");
    root.querySelector("input").classList.toggle("reverse", !comfortLow);
    root.querySelector(".tiles").innerHTML = [
      this._tile(this._t("heats"), `${level.hours}`, this._t("of_hours", { n: hours.length })),
      this._tile(this._t("may_cool"), `${this._number(level.floor, 1)}\u00a0°C`, `${this._t("target")} ${this._number(section.target, 1)}\u00a0°C`),
      this._costTile(section, level, hours),
    ].join("");
    root.querySelector(".chart").innerHTML = this._chart(
      hours,
      level.heat,
      savedLevel.heat,
      level.max_price,
      { usage: level.usage || section.usage }
    );
    root.querySelector(".legend").innerHTML = this._legend(
      this._t("heat_hour"),
      this._t("floor_hour"),
      level.usage || section.usage ? `<span><i class="sw usage"></i>${this._t("guessed_use")}</span>` : ""
    );
    root.querySelector(".extra").innerHTML = "";
    root.querySelector(".saving").innerHTML =
      level.saving === undefined
        ? ""
        : this._saving(
            this._t("without_steering"),
            level.cost + level.saving,
            this._t("this_setting"),
            level.cost,
            level.saving
          );
    root.querySelector(".band").innerHTML = this._band(section, level);
    const model = section.model;
    const modelNote = model
      ? ` ${this._t(model.cop ? "model_note_cop" : "model_note", {
          cop0: model.cop ? this._number(model.cop.at_0, 1) : "",
          cop7: model.cop ? this._number(model.cop.at_7, 1) : "",
          hours: model.hours,
          base: model.base_w,
          slope: this._number(model.w_per_degree, 0),
          r2: `R² ${this._number(model.r2, 2)}`,
          source: this._t(section.outdoor_source === "forecast" ? "forecast" : "outdoor_now"),
        })}`
      : "";
    const savingNote =
      level.saving === undefined
        ? ""
        : ` ${this._t("saving_note_hp", { target: `${this._number(section.target, 1)}\u00a0°C` })}`;
    root.querySelector(".note").textContent = hours.length
      ? `${this._t("heat_note")}${modelNote}${savingNote}`
      : this._t("no_prices");
  }

  _costTile(section, level, hours) {
    const kwh = this._number(level.kwh, 1);
    if (section.usage_source === "temperature") {
      return this._tile(
        this._t("expected_cost"),
        this._euro(level.cost),
        this._t("modelled_kwh", { kwh, n: hours.length })
      );
    }
    if (section.usage) {
      return this._tile(this._t("expected_cost"), this._euro(level.cost), this._t("guessed_kwh", { kwh }));
    }
    return this._tile(this._t("up_to"), this._euro(level.cost), this._t("rated_kwh", { kwh }));
  }

  _ev(root, section, level, savedLevel, hours) {
    const on = hours.map(() => (level.allowance_w > 0 ? 1 : 0));
    const savedOn = hours.map(() => (savedLevel.allowance_w > 0 ? 1 : 0));
    const mood =
      level.setting === 0
        ? this._t("solar_only")
        : level.setting === 10
          ? this._t("charge_now")
          : `${Math.round(level.share * 100)}%`;
    root.querySelector(".mood").textContent = `${level.setting} · ${mood}`;
    root.querySelector(".left").textContent = this._t("solar_only");
    root.querySelector(".right").textContent = this._t("charge_now");
    root.querySelector("input").classList.add("reverse");
    const car = section.car;
    const ready = section.ready_by;
    if (ready && ready.enabled) {
      this._readyBy(root, section, ready, hours, car);
      return;
    }
    const best = car ? car.window : this._bestWindow(section);
    root.querySelector(".tiles").innerHTML = [
      car
        ? this._tile(
            this._t("car"),
            `${car.soc}%`,
            car.need_kwh > 0
              ? this._t("car_needs", { kwh: this._number(car.need_kwh, 1), target: car.target })
              : this._t("car_full", { target: car.target })
          )
        : this._tile(
            this._t("grid_power"),
            level.allowance_w ? `${this._number(level.allowance_w / 1000, 1)}\u00a0kW` : this._t("none"),
            level.allowance_w ? `/ ${this._number(section.top_w / 1000, 1)}\u00a0kW` : this._t("surplus")
          ),
      ...this._bestTiles(best, hours, level),
    ].join("");
    root.querySelector(".chart").innerHTML = this._chart(hours, on, savedOn, null, { best });
    root.querySelector(".legend").innerHTML = this._legend(
      this._t("grid_hour"),
      this._t("surplus_hour"),
      best ? `<span><i class="sw best"></i>${this._t("best_window")}</span>` : ""
    );
    root.querySelector(".extra").innerHTML = !car && (section.best || []).length
      ? `<span class="chips-label">${this._t("charge_for")}</span>${section.best
          .map(
            (window) =>
              `<button class="chip${best && best.hours === window.hours ? " active" : ""}" data-hours="${window.hours}">${window.hours}\u00a0h</button>`
          )
          .join("")}`
      : "";
    root.querySelector(".extra").innerHTML += this._readyToggle(ready);
    root.querySelector(".saving").innerHTML =
      best && best.now_cost !== undefined
        ? this._saving(
            this._t("charge_now_cost"),
            best.now_cost,
            this._t("best_start_cost"),
            best.cost,
            best.saving
          )
        : "";
    root.querySelector(".band").innerHTML = "";
    const carNote = car
      ? ` ${this._t("car_note", { capacity: this._number(car.capacity_kwh, 1), target: car.target })}${
          best && !best.fits ? ` ${this._t("car_no_fit")}` : ""
        }`
      : "";
    root.querySelector(".note").textContent = hours.length
      ? `${this._t("best_note")}${carNote} ${this._t("saving_note_ev")} ${this._t("ev_note")}${
          ready && ready.switch_entity ? ` ${this._t("ready_note_off")}` : ""
        }`
      : this._t("no_prices");
  }

  _readyToggle(ready) {
    if (!ready || !ready.switch_entity) return "";
    const when = this._clock().format(new Date(ready.ready));
    return `<button class="chip${ready.enabled ? " active" : ""}" data-toggle="${escape(ready.switch_entity)}">${this._t("ready_toggle", { time: when })}</button>`;
  }

  _readyBy(root, section, ready, hours, car) {
    const schedule = ready.schedule;
    const on = hours.map((_, index) => (ready.charge_hours.includes(index) ? 1 : 0));
    const kwh = (value) => this._number(value, 1);
    let status;
    if (ready.connected === false) status = this._t("ready_unplugged");
    else if (!schedule || !car) status = this._t("ready_no_car");
    else if (schedule.done) status = this._t("car_full", { target: car.target });
    else if (schedule.must_charge_now) status = this._t("ready_now");
    else if (schedule.short_kwh > 0) status = this._t("ready_short", { kwh: kwh(schedule.short_kwh) });
    else status = this._t("ready_on_track", { n: ready.charge_hours.length });
    const tiles = [];
    if (car) {
      tiles.push(
        this._tile(
          this._t("car"),
          `${car.soc}%`,
          car.need_kwh > 0
            ? this._t("car_needs", { kwh: kwh(car.need_kwh), target: car.target })
            : this._t("car_full", { target: car.target })
        )
      );
    }
    tiles.push(this._tile(this._t("ready_by"), this._clock().format(new Date(ready.ready)), status));
    if (schedule && !schedule.done && ready.connected !== false) {
      tiles.push(
        ready.source === "plan"
          ? this._tile(this._t("plan_car"), `${kwh(schedule.need_kwh)} kWh`, this._t("ready_planned"))
          : this._tile(
              this._t("charge_cost"),
              this._euro(schedule.cost),
              `${kwh(schedule.planned_kwh)} kWh`
            )
      );
    }
    root.querySelector(".tiles").innerHTML = tiles.join("");
    root.querySelector(".chart").innerHTML = this._chart(hours, on, on, null);
    root.querySelector(".legend").innerHTML = `<span><i class="sw on"></i>${this._t("ready_hour")}</span>
      <span><i class="sw off"></i>${this._t("surplus_hour")}</span>`;
    root.querySelector(".extra").innerHTML = this._readyToggle(ready);
    root.querySelector(".saving").innerHTML = "";
    root.querySelector(".band").innerHTML = "";
    root.querySelector(".note").textContent = hours.length
      ? this._t(ready.source === "plan" ? "ready_note_plan" : "ready_note_prices")
      : this._t("no_prices");
  }

  _clock() {
    const config = this._hass.config || {};
    const locale = this._hass.locale || {};
    return new Intl.DateTimeFormat(locale.language || "en", {
      hour: "2-digit",
      minute: "2-digit",
      timeZone: locale.time_zone === "local" ? undefined : config.time_zone,
    });
  }

  _battery(root, section, hours) {
    const actions = hours.map(() => "idle");
    (section.hours || []).forEach((hour) => {
      actions[hour.index] = hour.action;
    });
    root.querySelector(".tiles").innerHTML = [
      this._tile(
        this._t("from_grid"),
        `${this._number(section.charge_kwh, 1)}\u00a0kWh`,
        this._t("costs", { amount: this._euro(section.charge_cost) })
      ),
      this._tile(
        this._t("to_grid"),
        `${this._number(section.export_kwh, 1)}\u00a0kWh`,
        this._t("earns", { amount: this._euro(section.export_earnings) })
      ),
      this._tile(
        this._t("net"),
        `${section.net < 0 ? "−" : "+"}${this._euro(Math.abs(section.net))}`,
        this._t("net_sub")
      ),
    ].join("");
    root.querySelector(".saving").innerHTML = "";
    root.querySelector(".chart").innerHTML = this._chart(hours, actions, actions, null, {
      battery: section.hours || [],
    });
    root.querySelector(".legend").innerHTML = `<span><i class="sw charge"></i>${this._t("charge_hour")}</span>
      <span><i class="sw export"></i>${this._t("export_hour")}</span>
      <span><i class="sw off"></i>${this._t("idle_hour")}</span>`;
    root.querySelector(".extra").innerHTML = this._batteryRows(section, hours);
    root.querySelector(".band").innerHTML = "";
    const source =
      section.source !== "plan" ? "source_none" : section.acted_on ? "source_plan" : "source_preview";
    const notes = [this._t(source)];
    if (!section.grid_charge) notes.push(this._t("grid_charge_off"));
    if (!section.export) notes.push(this._t("export_off"));
    root.querySelector(".note").textContent = hours.length
      ? notes.join(" ")
      : this._t("no_prices");
  }

  _plan(root, plan) {
    const hours = plan.hours || [];
    const kwh = (value) => `${this._number(value, 1)}\u00a0kWh`;
    const tiles = [
      this._tile(this._t("plan_cost"), this._euro(plan.cost), this._t("plan_hours", { n: hours.length })),
    ];
    if (plan.plans_car) {
      tiles.push(
        this._tile(
          this._t("plan_car"),
          kwh(plan.car_planned_kwh),
          plan.car_short_kwh > 0
            ? this._t("plan_car_short", { kwh: this._number(plan.car_short_kwh, 1) })
            : this._t("plan_car_sub")
        )
      );
    }
    root.querySelector(".tiles").innerHTML = tiles.join("");
    root.querySelector(".saving").innerHTML = this._saving(
      this._t("without_steering"),
      plan.unmanaged_cost,
      this._t("plan_this"),
      plan.cost,
      plan.saving
    );
    root.querySelector(".chart").innerHTML = "";
    root.querySelector(".legend").innerHTML = "";
    root.querySelector(".band").innerHTML = "";
    root.querySelector(".explain").innerHTML = this._explanation(plan);
    root.querySelector(".extra").innerHTML = hours.length ? this._planTable(hours, plan.plans_car) : "";
    const reply = root.querySelector(".wish-reply");
    if (plan.wish && !this._wishBusy && plan.wish.at !== this._wishShown) {
      this._wishShown = plan.wish.at;
      reply.textContent = plan.wish.error || plan.wish.reply || this._t("wish_nothing");
    }
    root.querySelector(".note").textContent = hours.length
      ? `${this._t(plan.follow ? "plan_follow" : "plan_not_followed")} ${this._t("plan_note")}`
      : this._t("no_prices");
  }

  _explanation(plan) {
    // The AI helper's summary when there is one, else the plan's overview.
    if (plan.summary) {
      return `<div class="explain-text"><b>${this._t("plan_ai_summary")}</b> ${escape(plan.summary)}</div>`;
    }
    const ov = plan.overview;
    if (!ov) return "";
    const euro = (value) => this._euro(value, 2);
    const parts = [this._t("ov_cost", { cost: euro(ov.cost_eur), saving: euro(ov.saving_eur) })];
    if (ov.cheapest && ov.dearest) {
      parts.push(
        this._t("ov_prices", {
          cheapest: ov.cheapest,
          cheapest_price: euro(ov.cheapest_price),
          dearest: ov.dearest,
          dearest_price: euro(ov.dearest_price),
        })
      );
    }
    if (ov.grid_charge_kwh) {
      parts.push(this._t("ov_charge", { kwh: this._number(ov.grid_charge_kwh, 1), price: euro(ov.grid_charge_price) }));
    }
    if (ov.sold_kwh) {
      parts.push(this._t("ov_sell", { kwh: this._number(ov.sold_kwh, 1), price: euro(ov.sold_price) }));
    }
    if (ov.car_kwh) parts.push(this._t("ov_car", { kwh: this._number(ov.car_kwh, 1) }));
    if (ov.preheat_hours || ov.cool_hours) {
      parts.push(this._t("ov_heat", { preheat: ov.preheat_hours, cool: ov.cool_hours }));
    }
    return `<div class="explain-text">${escape(parts.join(" "))}</div>`;
  }

  _reason(reason) {
    // One of the plan's reasons for an hour, in the user's language.
    const known = (value) => value !== null && value !== undefined;
    const values = {
      price: known(reason.price) ? this._euro(reason.price, 2) : "",
      later_price: known(reason.later_price) ? this._euro(reason.later_price, 2) : "",
      later: reason.later || "",
      setpoint: known(reason.setpoint) ? `${this._number(reason.setpoint, 1)}\u00a0°C` : "",
    };
    let key = `r_${reason.reason}`;
    if (reason.reason === "car_cheap" && !reason.later) key = "r_car_cheap_any";
    if (reason.reason === "sell" && !known(reason.later_price)) key = "r_sell_any";
    if (reason.reason === "grid_charge" && !known(reason.later_price)) key = "r_grid_charge_any";
    if (reason.reason === "let_cool" && !known(reason.setpoint)) key = "r_let_cool_any";
    if (reason.reason === "preheat" && !known(reason.setpoint)) key = "r_preheat_any";
    return this._t(key, values);
  }

  _planTable(hours, car) {
    const config = this._hass.config || {};
    const locale = this._hass.locale || {};
    const clock = new Intl.DateTimeFormat(locale.language || "en", {
      hour: "2-digit",
      minute: "2-digit",
      timeZone: locale.time_zone === "local" ? undefined : config.time_zone,
    });
    const heat = hours.some((hour) => hour.heating);
    const solar = hours.some((hour) => hour.solar_kwh > 0);
    const kwh = (value) => (value > 0 ? `${this._number(value, 1)}\u00a0kWh` : "");
    const head = [
      this._t("plan_time"),
      this._t("plan_price"),
      solar ? this._t("plan_solar") : null,
      this._t("plan_house"),
      this._t("plan_battery"),
      car ? this._t("plan_car") : null,
      heat ? this._t("plan_heat") : null,
      this._t("plan_cost_col"),
      this._t("plan_why"),
    ].filter((cell) => cell !== null);
    const rows = hours.map((hour) => {
      const battery = `${this._t(`b_${hour.battery}`)} · ${this._number(hour.soc, 0)}%`;
      const cells = [clock.format(new Date(hour.start)), this._euro(hour.marginal_price, 2)];
      if (solar) cells.push(kwh(hour.solar_kwh));
      cells.push(kwh(hour.house_kwh), escape(battery));
      if (car) cells.push(kwh(hour.car_kwh));
      if (heat) {
        // The indoor temperature the house reaches, the setpoint on hover.
        const known = (value) => value !== null && value !== undefined;
        const indoor = known(hour.indoor) ? ` → ${this._number(hour.indoor, 1)}\u00a0°C` : "";
        const title = known(hour.setpoint)
          ? ` title="${this._number(hour.setpoint, 1)} °C"`
          : "";
        cells.push(hour.heating ? `<span${title}>${this._t(`h_${hour.heating}`)}${indoor}</span>` : "");
      }
      cells.push(this._euro(hour.cost));
      cells.push(`<span class="why">${escape((hour.reasons || []).map((r) => this._reason(r)).join("; "))}</span>`);
      return `<tr class="${hour.battery}">${cells.map((cell) => `<td>${cell}</td>`).join("")}</tr>`;
    });
    return `<div class="plan-table"><table>
        <thead><tr>${head.map((cell) => `<th>${cell}</th>`).join("")}</tr></thead>
        <tbody>${rows.join("")}</tbody>
      </table></div>`;
  }

  _batteryRows(section, hours) {
    // Runs of hours with the same action, as one row each.
    const runs = [];
    (section.hours || []).forEach((hour) => {
      const last = runs[runs.length - 1];
      if (last && last.action === hour.action && last.end === hour.index) {
        last.end = hour.index + 1;
        last.kwh += hour.kwh;
        last.amount += hour.amount;
      } else {
        runs.push({ action: hour.action, start: hour.index, end: hour.index + 1, kwh: hour.kwh, amount: hour.amount });
      }
    });
    if (!runs.length) {
      return hours.length ? `<div class="rows-empty">${this._t("no_battery_hours")}</div>` : "";
    }
    const clock = (index) =>
      index < hours.length
        ? hours[index].start.slice(11, 16)
        : `${String((Number(hours[hours.length - 1].start.slice(11, 13)) + 1) % 24).padStart(2, "0")}:00`;
    return `<div class="rows">${runs
      .map((run) => {
        const charge = run.action === "charge";
        return `<div class="row ${run.action}"><i class="sw ${run.action}"></i>
          <span class="when">${clock(run.start)}–${clock(run.end)}</span>
          <span class="what">${this._t(charge ? "charge_row" : "export_row")}</span>
          <span class="kwh">${this._number(run.kwh, 1)}\u00a0kWh</span>
          <span class="amount">${charge ? "−" : "+"}${this._euro(run.amount)}</span></div>`;
      })
      .join("")}</div>`;
  }

  _saving(label, before, afterLabel, after, saving) {
    const share = before > 0 ? Math.round((saving / before) * 100) : 0;
    const width = before > 0 ? Math.max(0, Math.min(100, (after / before) * 100)) : 100;
    const result =
      saving >= 0.01
        ? `${this._t("you_save")} <b>${this._euro(saving)}</b> (${share}%)`
        : this._t("same_cost");
    return `<div class="compare">
        <div class="bar-row"><span class="name">${label}</span><span class="track-bar"><i style="width:100%"></i></span><b>${this._euro(before)}</b></div>
        <div class="bar-row now"><span class="name">${afterLabel}</span><span class="track-bar"><i style="width:${width}%"></i></span><b>${this._euro(after)}</b></div>
      </div>
      <div class="result${saving >= 0.01 ? " good" : ""}">${result}</div>`;
  }

  _bestWindow(section) {
    const best = section.best || [];
    if (!best.length) return null;
    const wanted = this._evHours || 3;
    return best.find((window) => window.hours === wanted) || best[best.length - 1];
  }

  _bestTiles(best, hours, level) {
    if (!best) {
      return [
        this._tile(this._t("per_hour"), this._euro(level.cost_per_hour), this._t("average_price")),
        this._tile(this._t("max_hour"), this._euro(level.max_cost_per_hour), this._t("at_most")),
      ];
    }
    const start = hours[best.start].start.slice(11, 16);
    const lastHour = Number(hours[best.start + best.hours - 1].start.slice(11, 13));
    const end = `${String((lastHour + 1) % 24).padStart(2, "0")}:00`;
    return [
      this._tile(this._t("best_start"), start, this._t("until", { end })),
      this._tile(
        this._t("charge_cost"),
        this._euro(best.cost),
        `${this._number(best.kwh, 1)}\u00a0kWh · ${this._t("avg", { price: this._euro(best.average, 3) })}`
      ),
    ];
  }

  _tile(label, value, sub) {
    return `<div class="tile"><div class="label">${label}</div>
      <div class="value">${value}</div><div class="sub">${sub}</div></div>`;
  }

  _legend(on, off, extra = "") {
    return `<span><i class="sw on"></i>${on}</span>
      <span><i class="sw off"></i>${off}</span>
      <span><i class="sw changed"></i>${this._t("changes")}</span>${extra}`;
  }

  _chart(hours, on, savedOn, limit, extra = {}) {
    if (!hours.length) return "";
    const W = 600;
    const H = 190;
    const left = 44;
    const right = 8;
    const top = 26;
    const bottom = 26;
    const prices = hours.map((hour) => hour.price);
    const hi = Math.max(...prices, limit || 0, 0.01);
    const lo = Math.min(...prices, 0);
    const y = (price) => top + ((hi - price) / (hi - lo)) * (H - top - bottom);
    const step = (W - left - right) / hours.length;
    const gap = Math.min(3, step * 0.2);
    const zero = y(0);
    let svg = "";
    if (extra.best) {
      const x0 = left + extra.best.start * step;
      svg += `<rect class="best" x="${x0}" y="${top - 6}" width="${extra.best.hours * step}" height="${H - top - bottom + 6}" rx="6"/>`;
    }
    [hi, (hi + lo) / 2, lo].forEach((price) => {
      svg += `<line class="grid" x1="${left}" x2="${W - right}" y1="${y(price)}" y2="${y(price)}"/>
        <text class="axis" x="${left - 6}" y="${y(price) + 4}" text-anchor="end">${this._number(price, 2)}</text>`;
    });
    hours.forEach((hour, i) => {
      const x = left + i * step + gap / 2;
      const top_ = Math.min(y(hour.price), zero);
      const height = Math.max(Math.abs(y(hour.price) - zero), 1.5);
      const cls =
        typeof on[i] === "string"
          ? `bar ${on[i] === "idle" ? "off" : on[i]}`
          : on[i]
            ? "bar on"
            : "bar off";
      svg += `<rect class="${cls}" x="${x}" y="${top_}" width="${step - gap}" height="${height}" rx="${Math.min(3, (step - gap) / 2)}">
        <title>${escape(hour.start.slice(11, 16))} · ${this._euro(hour.price, 3)}/kWh${this._batteryTitle(extra.battery, i, hour)}</title></rect>`;
      if (on[i] !== savedOn[i]) {
        svg += `<circle class="changed" cx="${x + (step - gap) / 2}" cy="${top_ - 7}" r="3.5"/>`;
      }
      const hourOfDay = Number(hour.start.slice(11, 13));
      if (i === 0 || hourOfDay % 3 === 0) {
        const label = i === 0 ? this._t("now") : `${String(hourOfDay).padStart(2, "0")}`;
        svg += `<text class="axis${i === 0 ? " now" : ""}" x="${x + (step - gap) / 2}" y="${H - 8}" text-anchor="middle">${label}</text>`;
      }
    });
    if (limit !== null && limit !== undefined && limit > lo && limit < hi) {
      svg += `<line class="limit" x1="${left}" x2="${W - right}" y1="${y(limit)}" y2="${y(limit)}"/>
        <text class="limit-label" x="${W - right}" y="${y(limit) - 4}" text-anchor="end">${this._t("limit")} ${this._euro(limit, 3)}</text>`;
    }
    svg += `<text class="axis" x="${left - 6}" y="${top - 14}" text-anchor="end">${this._t("unit")}</text>`;
    if (extra.usage && extra.usage.length === hours.length) {
      const peak = Math.max(...extra.usage, 0.1);
      const span = H - top - bottom;
      const uy = (kwh) => top + span * 0.1 + (1 - kwh / peak) * span * 0.9;
      const cx = (i) => left + i * step + step / 2;
      svg += `<polyline class="usage" points="${extra.usage.map((kwh, i) => `${cx(i)},${uy(kwh)}`).join(" ")}"/>`;
      extra.usage.forEach((kwh, i) => {
        svg += `<circle class="usage" cx="${cx(i)}" cy="${uy(kwh)}" r="2.5"><title>${this._number(kwh, 2)} kWh</title></circle>`;
      });
      svg += `<text class="axis usage-label" x="${W - right}" y="${top - 14}" text-anchor="end">${this._t("guessed_use")} · max ${this._number(peak, 1)} kWh</text>`;
    }
    svg += `<line class="zero" x1="${left}" x2="${W - right}" y1="${zero}" y2="${zero}"/>`;
    return `<svg viewBox="0 0 ${W} ${H}" role="img">${svg}</svg>`;
  }

  _batteryTitle(battery, index, hour) {
    const entry = (battery || []).find((item) => item.index === index);
    if (!entry) return "";
    const charge = entry.action === "charge";
    const price = charge || hour.feed_in === null || hour.feed_in === undefined ? "" : ` @ ${this._euro(hour.feed_in, 3)}`;
    return ` · ${this._t(charge ? "charge_row" : "export_row")} ${this._number(entry.kwh, 1)} kWh${price} · ${charge ? "−" : "+"}${this._euro(entry.amount)}`;
  }

  _band(section, level) {
    const lo = Math.min(section.minimum, section.target) - 0.5;
    const hi = section.target + 0.5;
    const pos = (value) => `${((value - lo) / (hi - lo)) * 100}%`;
    const text = this._t("band", {
      target: `<b>${this._number(section.target, 1)}\u00a0°C</b>`,
      floor: `<b>${this._number(level.floor, 1)}\u00a0°C</b>`,
    });
    return `<div class="track">
        <div class="range" style="left:${pos(level.floor)};right:calc(100% - ${pos(section.target)})"></div>
        <div class="mark min" style="left:${pos(section.minimum)}"><span>${this._t("minimum")}<br>${this._number(section.minimum, 1)}°</span></div>
        ${level.floor < section.target ? `<div class="mark floor" style="left:${pos(level.floor)}"><span>${this._t("floor")}<br>${this._number(level.floor, 1)}°</span></div>` : ""}
        <div class="mark target" style="left:${pos(section.target)}"><span>${this._t("target")}<br>${this._number(section.target, 1)}°</span></div>
      </div>
      <div class="band-text">${text}</div>`;
  }
}


class HyxiEnergyPanel extends HTMLElement {
  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  set narrow(narrow) {
    this._narrow = narrow;
    if (this._menu) this._menu.narrow = narrow;
  }

  _sensors() {
    return Object.keys(this._hass.states)
      .filter((id) => (this._hass.states[id].attributes || {}).card === CARD)
      .sort();
  }

  _render() {
    if (!this._hass) return;
    if (!this.shadowRoot) {
      this.attachShadow({ mode: "open" });
      this.shadowRoot.innerHTML = `<style>${PANEL_STYLE}</style>
        <div class="toolbar"><span class="menu"></span><div class="name"></div></div>
        <div class="cards"></div>`;
      this._menu = document.createElement("ha-menu-button");
      this._menu.narrow = this._narrow;
      this.shadowRoot.querySelector(".menu").appendChild(this._menu);
    }
    this._menu.hass = this._hass;
    this.shadowRoot.querySelector(".name").textContent = text(this._hass, "panel");
    // One card per section, so the heat pump and the car sit side by side
    // where there is room.
    const configs = [];
    this._sensors().forEach((entity) => {
      const attrs = this._hass.states[entity].attributes;
      MODES.filter((show) => attrs[show])
        .forEach((show) => configs.push({ entity, show }));
    });
    const key = JSON.stringify(configs);
    const cards = this.shadowRoot.querySelector(".cards");
    if (key !== this._key) {
      this._key = key;
      cards.innerHTML = "";
      configs.forEach((config) => {
        const card = document.createElement(CARD);
        card.setConfig(config);
        cards.appendChild(card);
      });
      if (!configs.length) {
        const empty = document.createElement("div");
        empty.className = "empty";
        empty.textContent = text(this._hass, "panel_empty");
        cards.appendChild(empty);
      }
    }
    cards.querySelectorAll(CARD).forEach((card) => {
      card.hass = this._hass;
    });
  }
}

const PANEL_STYLE = `
  :host { display: block; min-height: 100%; background: var(--primary-background-color); }
  .toolbar { display: flex; align-items: center; height: var(--header-height, 56px); padding: 0 12px;
    background: linear-gradient(135deg, ${BLUE}, #4f8bff); color: #fff; font-size: 20px; font-weight: 500;
    --mdc-icon-button-ink-color: #fff; --app-header-text-color: #fff; }
  .name { margin-left: 8px; }
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 520px)); gap: 16px;
    padding: 16px; justify-content: center; }
  .empty { color: var(--secondary-text-color); padding: 24px; text-align: center; }
`;

const STYLE = `
  :host { --hyxi-blue: ${BLUE}; --hyxi-blue-2: #4f8bff; --hyxi-orange: #ff8a3d; --hyxi-soft: rgba(22, 94, 255, 0.08); }
  ha-card { overflow: hidden; border-radius: var(--ha-card-border-radius, 16px); }
  .message { padding: 16px; color: var(--secondary-text-color); }
  .header { background: linear-gradient(135deg, var(--hyxi-blue), var(--hyxi-blue-2)); color: #fff; padding: 14px 16px 12px; }
  .title { font-size: 1.15rem; font-weight: 600; letter-spacing: 0.01em; }
  .tabs { display: flex; gap: 6px; margin-top: 10px; }
  .tabs.single { font-size: 0.85rem; opacity: 0.85; margin-top: 2px; }
  .tab { border: 0; border-radius: 999px; padding: 5px 14px; font: inherit; font-size: 0.85rem; cursor: pointer; color: #fff; background: rgba(255, 255, 255, 0.18); }
  .tab.active { background: #fff; color: var(--hyxi-blue); font-weight: 600; }
  .body { padding: 12px 16px 16px; }
  .tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
  .tile { background: var(--hyxi-soft); border-radius: 12px; padding: 8px 10px; min-width: 0; }
  .tile .label { font-size: 0.72rem; color: var(--secondary-text-color); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .tile .value { font-size: 1.25rem; font-weight: 700; color: var(--hyxi-blue); margin-top: 2px; white-space: nowrap; }
  .tile .sub { font-size: 0.72rem; color: var(--secondary-text-color); }
  .chart { margin-top: 10px; }
  svg { width: 100%; height: auto; display: block; }
  .bar.on { fill: var(--hyxi-blue); }
  .bar.off { fill: var(--disabled-text-color, #bdbdbd); opacity: 0.45; }
  .grid { stroke: var(--divider-color, #e0e0e0); stroke-width: 1; }
  .zero { stroke: var(--secondary-text-color); stroke-width: 1; opacity: 0.5; }
  .axis { fill: var(--secondary-text-color); font-size: 11px; }
  .axis.now { fill: var(--hyxi-blue); font-weight: 600; }
  .limit { stroke: var(--hyxi-orange); stroke-width: 1.5; stroke-dasharray: 5 4; }
  .limit-label { fill: var(--hyxi-orange); font-size: 11px; font-weight: 600; paint-order: stroke;
    stroke: var(--ha-card-background, var(--card-background-color, #fff)); stroke-width: 4px; stroke-linejoin: round; }
  circle.changed { fill: var(--hyxi-orange); }
  rect.best { fill: rgba(29, 179, 122, 0.14); stroke: #1db37a; stroke-width: 1.5; stroke-dasharray: 4 3; }
  polyline.usage { fill: none; stroke: #1db37a; stroke-width: 2; stroke-linejoin: round; }
  circle.usage { fill: #1db37a; }
  .usage-label { fill: #1db37a; font-weight: 600; }
  .sw.usage { background: #1db37a; border-radius: 50%; }
  .sw.best { background: rgba(29, 179, 122, 0.25); border: 1.5px dashed #1db37a; }
  .extra:empty { display: none; }
  .extra { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 0 0 10px; }
  .chips-label { font-size: 0.75rem; color: var(--secondary-text-color); margin-right: 2px; }
  .chip { border: 1px solid var(--divider-color, #e0e0e0); background: transparent; color: var(--primary-text-color);
    border-radius: 999px; padding: 3px 10px; font: inherit; font-size: 0.78rem; cursor: pointer; }
  .chip.active { background: var(--hyxi-blue); border-color: var(--hyxi-blue); color: #fff; font-weight: 600; }
  .legend { display: flex; flex-wrap: wrap; gap: 12px; font-size: 0.75rem; color: var(--secondary-text-color); margin: 4px 0 8px; }
  .legend span { display: inline-flex; align-items: center; gap: 5px; }
  .sw { width: 10px; height: 10px; border-radius: 3px; display: inline-block; }
  .sw.on { background: var(--hyxi-blue); }
  .sw.off { background: var(--disabled-text-color, #bdbdbd); opacity: 0.45; }
  .sw.changed { background: var(--hyxi-orange); border-radius: 50%; }
  .band:empty { display: none; }
  .track { position: relative; height: 8px; border-radius: 999px; background: var(--divider-color, #e0e0e0); margin: 10px 6px 34px; }
  .range { position: absolute; top: 0; bottom: 0; border-radius: 999px; background: linear-gradient(90deg, #7fb0ff, var(--hyxi-orange)); transition: left 0.2s ease; }
  .mark { position: absolute; top: -4px; width: 2px; height: 16px; background: var(--primary-text-color); transform: translateX(-1px); transition: left 0.2s ease; }
  .mark span { position: absolute; top: 18px; left: 50%; transform: translateX(-50%); font-size: 0.68rem; line-height: 1.15; text-align: center; white-space: nowrap; color: var(--secondary-text-color); }
  .mark.min { opacity: 0.5; }
  .mark.floor { background: #7fb0ff; }
  .mark.floor span { color: var(--hyxi-blue); font-weight: 600; }
  .mark.target { background: var(--hyxi-orange); }
  .band-text { font-size: 0.8rem; color: var(--primary-text-color); margin-bottom: 8px; }
  .slider { background: var(--hyxi-soft); border-radius: 14px; padding: 10px 12px 8px; }
  .mood { font-weight: 600; color: var(--hyxi-blue); margin-bottom: 4px; }
  input[type=range] { -webkit-appearance: none; appearance: none; width: 100%; height: 8px; border-radius: 999px; margin: 8px 0;
    background: linear-gradient(90deg, var(--hyxi-orange), var(--hyxi-blue)); outline: none; }
  input[type=range].reverse { background: linear-gradient(90deg, var(--hyxi-blue), var(--hyxi-orange)); }
  input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; appearance: none; width: 22px; height: 22px; border-radius: 50%;
    background: #fff; border: 3px solid var(--hyxi-blue); box-shadow: 0 1px 4px rgba(0, 0, 0, 0.25); cursor: pointer; }
  input[type=range]::-moz-range-thumb { width: 18px; height: 18px; border-radius: 50%; background: #fff; border: 3px solid var(--hyxi-blue); cursor: pointer; }
  .ends { display: flex; justify-content: space-between; font-size: 0.75rem; color: var(--secondary-text-color); }
  .status { font-size: 0.75rem; color: var(--secondary-text-color); margin-top: 4px; min-height: 1em; }
  .note { font-size: 0.72rem; color: var(--secondary-text-color); margin-top: 8px; }
  .explain-text { font-size: 0.82rem; line-height: 1.4; margin: 4px 0 8px; padding: 8px 10px;
    border-radius: 10px; background: var(--hyxi-soft); }
  .plan-table td .why { white-space: normal; display: inline-block; min-width: 12em; text-align: left;
    color: var(--secondary-text-color); }
  .wish { margin-top: 10px; }
  .wish-label { display: block; font-size: 0.78rem; font-weight: 600; margin-bottom: 4px; }
  .wish-row { display: flex; gap: 6px; align-items: stretch; }
  .wish-row textarea { flex: 1; resize: vertical; font: inherit; font-size: 0.82rem; padding: 6px 8px;
    border-radius: 8px; border: 1px solid var(--divider-color, #ccc);
    background: var(--card-background-color, #fff); color: var(--primary-text-color); }
  .wish-send { border: 0; border-radius: 8px; padding: 0 14px; font: inherit; font-weight: 600;
    background: var(--hyxi-blue); color: #fff; cursor: pointer; }
  .wish-reply { font-size: 0.78rem; margin-top: 6px; color: var(--secondary-text-color); }
  .slider[hidden] { display: none; }
  .bar.charge { fill: var(--hyxi-blue); }
  .bar.export { fill: #1db37a; }
  .sw.charge { background: var(--hyxi-blue); }
  .sw.export { background: #1db37a; }
  .saving:empty { display: none; }
  .saving { margin-top: 10px; padding: 8px 10px; border-radius: 12px; border: 1px solid var(--divider-color, #e0e0e0); }
  .bar-row { display: grid; grid-template-columns: 7.5em 1fr auto; align-items: center; gap: 8px; font-size: 0.78rem; margin: 3px 0; }
  .bar-row b { color: var(--primary-text-color); font-weight: 600; }
  .bar-row .name { color: var(--secondary-text-color); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .track-bar { height: 8px; border-radius: 999px; background: var(--divider-color, #e0e0e0); overflow: hidden; }
  .track-bar i { display: block; height: 100%; border-radius: 999px; background: var(--disabled-text-color, #9e9e9e); transition: width 0.2s ease; }
  .bar-row.now .track-bar i { background: var(--hyxi-blue); }
  .result { font-size: 0.82rem; margin-top: 4px; color: var(--secondary-text-color); }
  .result.good { color: #128a5c; }
  .result.good b { color: #128a5c; }
  .rows { display: flex; flex-direction: column; gap: 4px; width: 100%; }
  .row { display: grid; grid-template-columns: 12px 7.5em 1fr auto auto; align-items: center; gap: 8px; font-size: 0.8rem;
    padding: 5px 8px; border-radius: 10px; background: var(--hyxi-soft); }
  .row .sw { border-radius: 3px; }
  .row .kwh { color: var(--secondary-text-color); }
  .row .amount { font-weight: 600; min-width: 4.5em; text-align: right; }
  .row.charge .amount { color: var(--primary-text-color); }
  .row.export .amount { color: #128a5c; }
  .rows-empty { font-size: 0.8rem; color: var(--secondary-text-color); }
  .plan-table { width: 100%; max-height: 320px; overflow: auto; border-radius: 10px; background: var(--hyxi-soft); }
  .plan-table table { width: 100%; border-collapse: collapse; font-size: 0.76rem; }
  .plan-table th { position: sticky; top: 0; background: var(--card-background-color, #fff); text-align: left; font-weight: 600;
    color: var(--secondary-text-color); padding: 4px 6px; }
  .plan-table td { padding: 3px 6px; white-space: nowrap; border-top: 1px solid var(--divider-color, #e0e0e0); }
  .plan-table td:last-child, .plan-table th:last-child { text-align: right; }
  .plan-table tr.charge td:nth-child(3) { color: var(--hyxi-blue); font-weight: 600; }
  .plan-table tr.discharge td:nth-child(3) { color: #128a5c; font-weight: 600; }
`;

if (!customElements.get(PANEL)) {
  customElements.define(PANEL, HyxiEnergyPanel);
}

if (!customElements.get(CARD)) {
  customElements.define(CARD, HyxiComfortCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: CARD,
    name: "HYXI (Dev) Comfort & cost",
    description: "Prices of the coming hours, when the heat pump heats or the car charges, and the slider that sets it.",
    preview: false,
  });
}
