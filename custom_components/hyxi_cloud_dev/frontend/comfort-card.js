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
 *   show: heat_pump      # optional: heat_pump or ev, else both with tabs
 *   title: Comfort & cost  # optional
 *
 * The same file defines the sidebar's Energy Manager page (PANEL), which shows
 * the card for every preview sensor, so it is there without a dashboard.
 */

const CARD = "hyxi-dev-comfort-card";
const PANEL = "hyxi-dev-energy-panel";
const BLUE = "#165EFF";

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
    saves: "{amount} less than comfort first",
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
    panel_empty: "Nothing to show yet: the Energy Manager needs prices and a heat pump or an EV charger.",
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
    saves: "{amount} minder dan comfort eerst",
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
    panel_empty: "Nog niets te tonen: het energiebeheer heeft prijzen en een warmtepomp of laadpaal nodig.",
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
    const modes = ["heat_pump", "ev"].filter(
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
          <div class="chart"></div>
          <div class="legend"></div>
          <div class="extra"></div>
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
      this._evHours = Number(chip.dataset.hours);
      this._update();
    });
    const input = this.shadowRoot.querySelector("input");
    input.addEventListener("input", () => {
      this._previewSetting = Number(input.value);
      this._update();
    });
    input.addEventListener("change", () => this._save(Number(input.value)));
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

  _update() {
    const root = this.shadowRoot;
    const section = this._section();
    root.querySelectorAll(".tab").forEach((tab) =>
      tab.classList.toggle("active", tab.dataset.mode === this._mode)
    );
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
    const hours = this._stateObj.attributes.hours || [];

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
    root.querySelector(".note").textContent = hours.length
      ? `${this._t("heat_note")}${modelNote}`
      : this._t("no_prices");
  }

  _costTile(section, level, hours) {
    const kwh = this._number(level.kwh, 1);
    if (section.usage_source === "temperature") {
      const comfortFirst = section.levels[section.comfort_end === "low" ? 0 : 10];
      const saved = comfortFirst.cost - level.cost;
      const sub =
        saved >= 0.01
          ? this._t("saves", { amount: this._euro(saved) })
          : this._t("modelled_kwh", { kwh, n: hours.length });
      return this._tile(this._t("expected_cost"), this._euro(level.cost), sub);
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
    root.querySelector(".tiles").innerHTML = [
      this._tile(
        this._t("grid_power"),
        level.allowance_w ? `${this._number(level.allowance_w / 1000, 1)}\u00a0kW` : this._t("none"),
        level.allowance_w ? `/ ${this._number(section.top_w / 1000, 1)}\u00a0kW` : this._t("surplus")
      ),
      ...this._bestTiles(section, hours, level),
    ].join("");
    const best = this._bestWindow(section);
    root.querySelector(".chart").innerHTML = this._chart(hours, on, savedOn, null, { best });
    root.querySelector(".legend").innerHTML = this._legend(
      this._t("grid_hour"),
      this._t("surplus_hour"),
      best ? `<span><i class="sw best"></i>${this._t("best_window")}</span>` : ""
    );
    root.querySelector(".extra").innerHTML = (section.best || []).length
      ? `<span class="chips-label">${this._t("charge_for")}</span>${section.best
          .map(
            (window) =>
              `<button class="chip${best && best.hours === window.hours ? " active" : ""}" data-hours="${window.hours}">${window.hours}\u00a0h</button>`
          )
          .join("")}`
      : "";
    root.querySelector(".band").innerHTML = "";
    root.querySelector(".note").textContent = hours.length
      ? `${this._t("best_note")} ${this._t("ev_note")}`
      : this._t("no_prices");
  }

  _bestWindow(section) {
    const best = section.best || [];
    if (!best.length) return null;
    const wanted = this._evHours || 3;
    return best.find((window) => window.hours === wanted) || best[best.length - 1];
  }

  _bestTiles(section, hours, level) {
    const best = this._bestWindow(section);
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
      const cls = on[i] ? "bar on" : "bar off";
      svg += `<rect class="${cls}" x="${x}" y="${top_}" width="${step - gap}" height="${height}" rx="${Math.min(3, (step - gap) / 2)}">
        <title>${escape(hour.start.slice(11, 16))} · ${this._euro(hour.price, 3)}/kWh</title></rect>`;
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
        <div class="mark floor" style="left:${pos(level.floor)}"><span>${this._t("floor")}<br>${this._number(level.floor, 1)}°</span></div>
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
      ["heat_pump", "ev"]
        .filter((show) => attrs[show])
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
