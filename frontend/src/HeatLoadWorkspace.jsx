import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";

const COMPONENT_TYPES = ["AW", "AF", "AT", "DA", "DE", "FB", "BE", "IW", "IT"];
const BOUNDARIES = ["outside", "unheated", "heated", "ground"];
const AREA_MODES = [
  ["direct", "Direkt"],
  ["exterior_walls", "Außenwände"],
  ["interior_walls", "Innenwände"],
  ["windows", "Fenster"],
];
const CONSTRUCTION_TYPES = [
  ["massive", "Massiv"],
  ["timber", "Holz"],
];
const AGE_CLASSES = [
  [1, "bis 1918"],
  [2, "1919 bis 1948"],
  [3, "1949 bis 1957"],
  [4, "1958 bis 1968"],
  [5, "1969 bis 1978"],
  [6, "1979 bis 1983"],
  [7, "1984 bis 1995"],
  [8, "ab 1995"],
];
const AIR_TIGHTNESS_OPTIONS = [
  [1, "Dichte Fenster"],
  [2, "Mittlere Dichtheit"],
  [3, "Erkennbare Undichtheit"],
];
const API_ROOM_TYPES = [
  [1, "Wohn-/Schlafraum"],
  [2, "Küche"],
  [3, "Bad"],
  [4, "Fensterloser Raum"],
  [5, "Sonstiger Raum"],
];
const FLOOR_ADJACENCIES = [
  ["heated", "Beheizter Raum"],
  ["unheated", "Unbeheizter Raum"],
  ["ground", "Erdreich"],
];
const CEILING_ADJACENCIES = [
  ["heated", "Beheizter Raum"],
  ["unheated", "Unbeheizter Raum"],
  ["outside", "Außenluft"],
];
const ROLE_LABELS = {
  owner: "Owner",
  employer: "Arbeitgeber",
  heizlast: "Heizlastberechnung",
};
const HEATLOAD_MODEL_PREFERENCES = [
  "gpt-4o",
  "gemini-3.1-pro-preview",
  "claude-opus-4-6",
  "gpt-5.2",
  "gpt-5.4",
  "gpt-5.5",
];
const HEATLOAD_MODEL_TIER_ORDER = ["flagship", "standard", "eco"];
const HEATLOAD_MODEL_TIER_LABELS = {
  flagship: "Flagschiff",
  standard: "Standard",
  eco: "Eco",
};

function roleLabel(role) {
  return ROLE_LABELS[role] || role || "Unbekannt";
}

function preferredHeatLoadModel(models, fallback = "") {
  const ids = new Set(models.map((model) => model.id));
  const preferred = HEATLOAD_MODEL_PREFERENCES.find((modelId) => ids.has(modelId));
  if (preferred) {
    return preferred;
  }
  if (fallback && ids.has(fallback)) {
    return fallback;
  }
  return models[0]?.id || fallback || "";
}

function heatLoadModelTier(model) {
  const tier = model?.vision_tier || model?.family || "standard";
  if (tier === "flagship") {
    return "flagship";
  }
  if (tier === "efficient") {
    return "eco";
  }
  if (tier === "eco") {
    return "eco";
  }
  return "standard";
}

function printFilePart(value, fallback) {
  const normalized = String(value || fallback || "")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[^A-Za-z0-9]+/g, "");
  return normalized || fallback;
}

function printDateStamp(date = new Date()) {
  const year = String(date.getFullYear());
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}${month}${day}`;
}

function numberValue(value) {
  return value === null || value === undefined ? "" : value;
}

function formatWatts(value) {
  return `${Math.round(Number(value || 0)).toLocaleString("de-DE")} W`;
}

function formatNumber(value, digits = 1) {
  return Number(value || 0).toLocaleString("de-DE", {
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  });
}

function fieldNumber(value) {
  if (value === "") {
    return null;
  }
  const parsed = Number(String(value).replace(",", "."));
  return Number.isFinite(parsed) ? parsed : null;
}

function normalizedPostalCode(value) {
  return String(value || "").match(/\b(\d{5})\b/)?.[1] || "";
}

function cleanProjectTitlePart(value) {
  return String(value || "").replace(/\s+/g, " ").replace(/^[,;\s]+|[,;\s]+$/g, "");
}

function projectTitleFromBuilding(building) {
  const address = cleanProjectTitlePart(building?.address);
  const postalCode = normalizedPostalCode(building?.postal_code);
  const customer = cleanProjectTitlePart(building?.customer);
  return [address, postalCode, customer].filter(Boolean).join(", ");
}

function withDerivedProjectTitle(project, building) {
  const title = projectTitleFromBuilding(building);
  if (!title) {
    return { ...project, building };
  }
  return { ...project, title, building: { ...building, project_name: title } };
}

function buildingWithClimateData(building, climate) {
  return {
    ...building,
    postal_code: climate.postal_code || building.postal_code,
    city: climate.city || building.city,
    climate_reference_city: climate.city || building.climate_reference_city || "",
    outside_temperature_c: climate.outside_temperature_c,
    annual_mean_temperature_c: climate.annual_mean_temperature_c,
    heating_period_mean_temperature_c: climate.heating_period_mean_temperature_c,
    climate_altitude_m: climate.climate_altitude_m,
    climate_zone: climate.climate_zone || "",
    climate_lat: climate.climate_lat,
    climate_lon: climate.climate_lon,
    climate_data_source: climate.climate_data_source || "bwp_klimadaten.csv",
  };
}

function roomHeatLoadFormula(room) {
  const additional = Number(room.additional_heatup_w || 0);
  if (additional > 0) {
    return `Phi_HL = ${formatWatts(room.transmission_w)} + ${formatWatts(room.ventilation?.heat_loss_w)} + ${formatWatts(additional)} = ${formatWatts(room.norm_heat_load_w)}`;
  }
  return `Phi_HL = ${formatWatts(room.transmission_w)} + ${formatWatts(room.ventilation?.heat_loss_w)} = ${formatWatts(room.norm_heat_load_w)}`;
}

function Section({ title, actions, children, className = "" }) {
  return (
    <section className={`heat-section ${className}`.trim()}>
      <div className="heat-section-header">
        <h2>{title}</h2>
        {actions ? <div className="heat-actions">{actions}</div> : null}
      </div>
      {children}
    </section>
  );
}

function TextField({ label, value, onChange, placeholder = "" }) {
  return (
    <label className="heat-field">
      <span>{label}</span>
      <input value={value || ""} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} />
    </label>
  );
}

function NumberField({ label, value, onChange, unit = "" }) {
  return (
    <label className="heat-field">
      <span>{label}</span>
      <div className="heat-number-field">
        <input
          type="number"
          step="0.01"
          value={numberValue(value)}
          onChange={(event) => onChange(fieldNumber(event.target.value))}
        />
        {unit ? <small>{unit}</small> : null}
      </div>
    </label>
  );
}

function SelectField({ label, value, options, onChange }) {
  return (
    <label className="heat-field">
      <span>{label}</span>
      <select value={value ?? ""} onChange={(event) => onChange(event.target.value)}>
        {options.map(([optionValue, labelText]) => (
          <option key={optionValue} value={optionValue}>
            {labelText}
          </option>
        ))}
      </select>
    </label>
  );
}

function HeatSubsection({ title, children }) {
  return (
    <div className="heat-subsection">
      <h3>{title}</h3>
      <div className="heat-form-grid">{children}</div>
    </div>
  );
}

function BuildingForm({ project, onChange }) {
  const building = project.building || {};

  function update(key, value) {
    onChange({ ...project, building: { ...building, [key]: value } });
  }

  return (
    <Section title="Gebäudedaten">
      <div className="heat-form-grid">
        <TextField label="Projekt" value={building.project_name} onChange={(value) => update("project_name", value)} />
        <TextField label="Kunde" value={building.customer} onChange={(value) => update("customer", value)} />
        <TextField label="Adresse" value={building.address} onChange={(value) => update("address", value)} />
        <NumberField label="Norm-Außentemperatur" value={building.outside_temperature_c} unit="C" onChange={(value) => update("outside_temperature_c", value)} />
        <NumberField label="Jahresmittel" value={building.annual_mean_temperature_c} unit="C" onChange={(value) => update("annual_mean_temperature_c", value)} />
        <NumberField label="Wärmebrückenzuschlag" value={building.thermal_bridge_u} unit="W/m2K" onChange={(value) => update("thermal_bridge_u", value)} />
        <NumberField label="n50" value={building.n50_h} unit="1/h" onChange={(value) => update("n50_h", value)} />
        <NumberField label="Abschirmung e" value={building.shielding_coefficient} onChange={(value) => update("shielding_coefficient", value)} />
        <NumberField label="Höhenkorrektur" value={building.height_correction} onChange={(value) => update("height_correction", value)} />
        <NumberField label="Erdreichfaktor" value={building.ground_reduction_factor} onChange={(value) => update("ground_reduction_factor", value)} />
        <label className="heat-toggle">
          <input
            type="checkbox"
            checked={Boolean(building.ventilation_enabled)}
            onChange={(event) => update("ventilation_enabled", event.target.checked)}
          />
          <span>Lüftungswärmeverlust berechnen</span>
        </label>
      </div>
    </Section>
  );
}

function ExtendedBuildingForm({ project, onChange, onPostalCodeLookup }) {
  const building = project.building || {};

  function update(key, value) {
    const nextBuilding = { ...building, [key]: value };
    const nextProject = ["address", "postal_code", "customer"].includes(key)
      ? withDerivedProjectTitle(project, nextBuilding)
      : { ...project, building: nextBuilding };
    onChange(nextProject);

    if (key === "postal_code") {
      const postalCode = normalizedPostalCode(value);
      if (postalCode) {
        onPostalCodeLookup?.(postalCode);
      }
    }
  }

  return (
    <Section title="Gebäudedaten">
      <HeatSubsection title="Projekt">
        <TextField label="Projekt" value={building.project_name} onChange={(value) => update("project_name", value)} />
        <TextField label="Projekt-Nr." value={building.project_number} onChange={(value) => update("project_number", value)} />
        <TextField label="Kunde" value={building.customer} onChange={(value) => update("customer", value)} />
        <TextField label="Ansprechpartner" value={building.contact_person} onChange={(value) => update("contact_person", value)} />
        <TextField label="Adresse" value={building.address} onChange={(value) => update("address", value)} />
        <TextField label="PLZ" value={building.postal_code} onChange={(value) => update("postal_code", value)} />
        <TextField label="Ort/Referenzort" value={building.city} onChange={(value) => update("city", value)} />
        <TextField label="Datum" value={building.calculation_date} onChange={(value) => update("calculation_date", value)} />
      </HeatSubsection>

      <HeatSubsection title="Geometrie">
        <NumberField label="Länge" value={building.building_length_m} unit="m" onChange={(value) => update("building_length_m", value)} />
        <NumberField label="Breite" value={building.building_width_m} unit="m" onChange={(value) => update("building_width_m", value)} />
        <NumberField label="Höhe" value={building.building_height_m} unit="m" onChange={(value) => update("building_height_m", value)} />
        <NumberField label="Geschosse" value={building.number_of_storeys} onChange={(value) => update("number_of_storeys", value)} />
        <NumberField label="Grundfläche" value={building.gross_floor_area_m2} unit="m2" onChange={(value) => update("gross_floor_area_m2", value)} />
        <NumberField label="Hüllfläche" value={building.envelope_area_m2} unit="m2" onChange={(value) => update("envelope_area_m2", value)} />
        <NumberField label="Bruttovolumen" value={building.external_volume_m3} unit="m3" onChange={(value) => update("external_volume_m3", value)} />
        <NumberField label="Innenvolumen" value={building.internal_volume_m3} unit="m3" onChange={(value) => update("internal_volume_m3", value)} />
      </HeatSubsection>

      <HeatSubsection title="DIN/TS-12831 Eingaben">
        <SelectField label="Bauweise" value={building.construction_type || "massive"} options={CONSTRUCTION_TYPES} onChange={(value) => update("construction_type", value)} />
        <SelectField label="Altersklasse" value={building.age_class || 8} options={AGE_CLASSES} onChange={(value) => update("age_class", fieldNumber(value))} />
        <SelectField label="Luftdichtheit" value={building.air_tightness || 2} options={AIR_TIGHTNESS_OPTIONS} onChange={(value) => update("air_tightness", fieldNumber(value))} />
        <NumberField label="Norm-Innentemperatur" value={building.design_inside_temperature_c} unit="C" onChange={(value) => update("design_inside_temperature_c", value)} />
        <NumberField label="Norm-Außentemperatur" value={building.outside_temperature_c} unit="C" onChange={(value) => update("outside_temperature_c", value)} />
        <NumberField label="Jahresmittel" value={building.annual_mean_temperature_c} unit="C" onChange={(value) => update("annual_mean_temperature_c", value)} />
        <NumberField label="Heizperiodenmittel" value={building.heating_period_mean_temperature_c} unit="C" onChange={(value) => update("heating_period_mean_temperature_c", value)} />
        <NumberField label="Höhe Referenzort" value={building.climate_altitude_m} unit="m" onChange={(value) => update("climate_altitude_m", value)} />
        <TextField label="Klimazone" value={building.climate_zone} onChange={(value) => update("climate_zone", value)} />
        <NumberField label="Wärmebrückenzuschlag" value={building.thermal_bridge_u} unit="W/m2K" onChange={(value) => update("thermal_bridge_u", value)} />
        <NumberField label="Wärmespeicher c_eff" value={building.thermal_capacity_wh_m3k} unit="Wh/m3K" onChange={(value) => update("thermal_capacity_wh_m3k", value)} />
      </HeatSubsection>

      <HeatSubsection title="Lüftung und Erdreich">
        <NumberField label="n50" value={building.n50_h} unit="1/h" onChange={(value) => update("n50_h", value)} />
        <NumberField label="Abschirmung e" value={building.shielding_coefficient} onChange={(value) => update("shielding_coefficient", value)} />
        <NumberField label="Höhenkorrektur" value={building.height_correction} onChange={(value) => update("height_correction", value)} />
        <NumberField label="Tiefe Bodenplatte" value={building.ground_depth_m} unit="m" onChange={(value) => update("ground_depth_m", value)} />
        <NumberField label="Grundwassertiefe" value={building.groundwater_depth_m} unit="m" onChange={(value) => update("groundwater_depth_m", value)} />
        <NumberField label="Erdreichumfang" value={building.ground_perimeter_m} unit="m" onChange={(value) => update("ground_perimeter_m", value)} />
        <NumberField label="Erdreichfaktor" value={building.ground_reduction_factor} onChange={(value) => update("ground_reduction_factor", value)} />
        <NumberField label="Faktor Schwankung" value={building.ground_annual_variation_factor} onChange={(value) => update("ground_annual_variation_factor", value)} />
        <label className="heat-toggle">
          <input
            type="checkbox"
            checked={Boolean(building.ventilation_enabled)}
            onChange={(event) => update("ventilation_enabled", event.target.checked)}
          />
          <span>Lüftungswärmeverlust berechnen</span>
        </label>
      </HeatSubsection>
    </Section>
  );
}

function ComponentEditor({ component, onChange, onDelete }) {
  function update(key, value) {
    onChange({ ...component, [key]: value });
  }

  return (
    <div className="heat-component-row">
      <TextField label="Richtung" value={component.orientation} onChange={(value) => update("orientation", value.toUpperCase())} />
      <label className="heat-field">
        <span>Bauteil</span>
        <select value={component.type || "AW"} onChange={(event) => update("type", event.target.value)}>
          {COMPONENT_TYPES.map((type) => (
            <option key={type} value={type}>
              {type}
            </option>
          ))}
        </select>
      </label>
      <label className="heat-field">
        <span>Grenzt an</span>
        <select value={component.boundary || "outside"} onChange={(event) => update("boundary", event.target.value)}>
          {BOUNDARIES.map((boundary) => (
            <option key={boundary} value={boundary}>
              {boundary}
            </option>
          ))}
        </select>
      </label>
      <SelectField label="Flächenmodus" value={component.area_mode || "direct"} options={AREA_MODES} onChange={(value) => update("area_mode", value)} />
      <NumberField label="DIN U-ID" value={component.predefined_thermal_transmittance_id} onChange={(value) => update("predefined_thermal_transmittance_id", value)} />
      <NumberField label="Zusatzdämmung" value={component.additional_insulation_cm} unit="cm" onChange={(value) => update("additional_insulation_cm", value)} />
      <NumberField label="Breite" value={component.width_m} unit="m" onChange={(value) => update("width_m", value)} />
      <NumberField label="Höhe/Länge" value={component.height_m} unit="m" onChange={(value) => update("height_m", value)} />
      <NumberField label="Bruttofläche" value={component.gross_area_m2} unit="m2" onChange={(value) => update("gross_area_m2", value)} />
      <NumberField label="Abzug" value={component.deduction_area_m2} unit="m2" onChange={(value) => update("deduction_area_m2", value)} />
      <NumberField label="Bauteilfläche" value={component.area_m2} unit="m2" onChange={(value) => update("area_m2", value)} />
      <NumberField label="U-Wert" value={component.u_value} unit="W/m2K" onChange={(value) => update("u_value", value)} />
      <NumberField label="DeltaU" value={component.thermal_bridge_u} unit="W/m2K" onChange={(value) => update("thermal_bridge_u", value)} />
      <NumberField label="Temp. Nachbar" value={component.adjacent_temperature_c} unit="C" onChange={(value) => update("adjacent_temperature_c", value)} />
      <NumberField label="Faktor" value={component.correction_factor} onChange={(value) => update("correction_factor", value)} />
      <button type="button" className="ghost-button heat-row-delete" onClick={onDelete}>
        Entfernen
      </button>
    </div>
  );
}

function RoomEditor({ room, result, onChange, onDelete }) {
  function update(key, value) {
    onChange({ ...room, [key]: value });
  }

  function updateComponent(componentId, nextComponent) {
    onChange({
      ...room,
      components: (room.components || []).map((component) => (component.id === componentId ? nextComponent : component)),
    });
  }

  function addComponent() {
    onChange({
      ...room,
      components: [
        ...(room.components || []),
        {
          id: `local_${Date.now()}`,
          orientation: "",
          type: "AW",
          boundary: "outside",
          area_mode: "direct",
          predefined_thermal_transmittance_id: 0,
          additional_insulation_cm: 0,
          width_m: null,
          height_m: null,
          gross_area_m2: null,
          area_m2: null,
          deduction_area_m2: 0,
          u_value: 0.24,
          thermal_bridge_u: 0.1,
        },
      ],
    });
  }

  function removeComponent(componentId) {
    onChange({ ...room, components: (room.components || []).filter((component) => component.id !== componentId) });
  }

  return (
    <article className="heat-room">
      <div className="heat-room-header">
        <div>
          <h3>{room.name || "Raum"}</h3>
          <p>
            {room.floor || "Geschoss"} | {formatWatts(result?.norm_heat_load_w)}
          </p>
        </div>
        <button type="button" className="ghost-button" onClick={onDelete}>
          Raum entfernen
        </button>
      </div>

      <div className="heat-form-grid compact">
        <TextField label="Geschoss" value={room.floor} onChange={(value) => update("floor", value)} />
        <TextField label="Raum-Nr." value={room.room_number} onChange={(value) => update("room_number", value)} />
        <TextField label="Bezeichnung" value={room.name} onChange={(value) => update("name", value)} />
        <SelectField label="DIN Raumtyp" value={room.api_room_type || 5} options={API_ROOM_TYPES} onChange={(value) => update("api_room_type", fieldNumber(value))} />
        <SelectField label="Bauweise" value={room.construction_type || "massive"} options={CONSTRUCTION_TYPES} onChange={(value) => update("construction_type", value)} />
        <SelectField label="Altersklasse" value={room.age_class || 8} options={AGE_CLASSES} onChange={(value) => update("age_class", fieldNumber(value))} />
        <SelectField label="Boden grenzt an" value={room.floor_adjacency || "heated"} options={FLOOR_ADJACENCIES} onChange={(value) => update("floor_adjacency", value)} />
        <SelectField label="Decke grenzt an" value={room.ceiling_adjacency || "heated"} options={CEILING_ADJACENCIES} onChange={(value) => update("ceiling_adjacency", value)} />
        <NumberField label="Innentemperatur" value={room.indoor_temperature_c} unit="C" onChange={(value) => update("indoor_temperature_c", value)} />
        <NumberField label="Außenwände" value={room.number_of_exterior_walls} onChange={(value) => update("number_of_exterior_walls", value)} />
        <NumberField label="Innenwände" value={room.number_of_interior_walls} onChange={(value) => update("number_of_interior_walls", value)} />
        <NumberField label="Breite" value={room.width_m} unit="m" onChange={(value) => update("width_m", value)} />
        <NumberField label="Länge" value={room.length_m} unit="m" onChange={(value) => update("length_m", value)} />
        <NumberField label="Fläche" value={room.area_m2} unit="m2" onChange={(value) => update("area_m2", value)} />
        <NumberField label="Höhe" value={room.height_m} unit="m" onChange={(value) => update("height_m", value)} />
        <NumberField label="Volumen" value={room.volume_m3} unit="m3" onChange={(value) => update("volume_m3", value)} />
        <NumberField label="Mindestluftwechsel" value={room.min_air_change_h} unit="1/h" onChange={(value) => update("min_air_change_h", value)} />
        <NumberField label="Zuluft" value={room.mechanical_supply_m3h} unit="m3/h" onChange={(value) => update("mechanical_supply_m3h", value)} />
        <NumberField label="Abluft" value={room.mechanical_exhaust_m3h} unit="m3/h" onChange={(value) => update("mechanical_exhaust_m3h", value)} />
        <NumberField label="Zulufttemp." value={room.supply_temperature_c} unit="C" onChange={(value) => update("supply_temperature_c", value)} />
        <NumberField label="Aufheizzuschlag" value={room.additional_heatup_w} unit="W" onChange={(value) => update("additional_heatup_w", value)} />
      </div>

      <div className="heat-result-strip">
        <span>Transmission {formatWatts(result?.transmission_w)}</span>
        <span>Lüftung {formatWatts(result?.ventilation?.heat_loss_w)}</span>
        <span>{formatNumber(result?.specific_w_m2)} W/m2</span>
        <span>{formatNumber(result?.specific_w_m3)} W/m3</span>
      </div>

      <div className="heat-component-list">
        {(room.components || []).map((component) => (
          <ComponentEditor
            key={component.id}
            component={component}
            onChange={(nextComponent) => updateComponent(component.id, nextComponent)}
            onDelete={() => removeComponent(component.id)}
          />
        ))}
      </div>
      <button type="button" className="secondary-button heat-add-button" onClick={addComponent}>
        Bauteil hinzufügen
      </button>
    </article>
  );
}

function ContextPanel({ project, onChange }) {
  const contextValue = [project.manual_context, project.rag_context].filter((value) => String(value || "").trim()).join("\n\n");

  return (
    <Section title="Zusatzkontext">
      <label className="heat-field full">
        <span>Kontext für Bauplananalyse</span>
        <textarea
          rows="7"
          value={contextValue}
          placeholder="Hinweise zu Gebäude, U-Werten, Norm-Außentemperatur, Raumhöhen oder Annahmen für die Analyse."
          onChange={(event) => onChange({ ...project, manual_context: event.target.value, rag_context: "" })}
        />
      </label>
    </Section>
  );
}

function optionalText(value, fallback = "-") {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function optionalNumber(value, digits = 1, unit = "") {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  return `${formatNumber(value, digits)}${unit ? ` ${unit}` : ""}`;
}

function optionalWatts(value) {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  return formatWatts(value);
}

function optionLabel(options, value, fallback = "-") {
  const match = options.find(([optionValue]) => String(optionValue) === String(value));
  return match?.[1] || fallback;
}

function boundaryLabel(value) {
  const labels = {
    outside: "Außenluft",
    unheated: "unbeheizt",
    heated: "beheizt",
    ground: "Erdreich",
  };
  return labels[value] || value || "-";
}

function boundaryShort(value) {
  const labels = {
    outside: "e",
    unheated: "u",
    heated: "ij",
    ground: "g",
  };
  return labels[value] || "-";
}

function reportDate(building) {
  return building?.calculation_date || new Date().toLocaleDateString("de-DE");
}

function pageHeader(project, code, title, pageLabel) {
  const building = project.building || {};
  return (
    <div className="heat-print-header">
      <div>
        <strong>Heizlastberechnung nach NA DIN EN 12831-1:2020</strong>
        <span>{code}: {title}</span>
      </div>
      <div>
        <span>{optionalText(building.project_name || project.title)}</span>
        <span>{pageLabel}</span>
      </div>
    </div>
  );
}

function FieldTable({ rows }) {
  return (
    <div className="heat-print-fields">
      {rows.map(([label, value, symbol], index) => (
        <div key={`${label}-${index}`} className="heat-print-field-row">
          <span>{label}</span>
          <small>{symbol || ""}</small>
          <strong>{value}</strong>
        </div>
      ))}
    </div>
  );
}

function StructuredCalculationReport({ project }) {
  const building = project.building || {};
  const calculation = project.calculation || {};
  const summary = calculation.summary || {};
  const rooms = calculation.rooms || [];
  const sourceRooms = new Map((project.rooms || []).map((room) => [room.id, room]));
  const notes = project.extraction?.notes || [];
  const projectName = optionalText(building.project_name || project.title, "Heizlastberechnung");
  const objectAddress = [building.address, [building.postal_code, building.city].filter(Boolean).join(" ")]
    .filter((value) => String(value || "").trim())
    .join(", ");
  const heatLossCoefficient = Number(summary.heat_loss_coefficient_wk || 0);
  const thermalCapacity =
    Number(building.thermal_capacity_wh_m3k || 0) * Number(summary.external_volume_m3 || summary.volume_m3 || 0);
  const timeConstant = heatLossCoefficient > 0 ? thermalCapacity / heatLossCoefficient : 0;
  const byBoundary = summary.transmission_by_boundary_w || {};

  return (
    <Section title="Berechnung und Ausdruck" className="heat-print-area">
      <div className="heat-print-document">
        <article className="heat-print-page heat-cover-page">
          <div className="heat-cover-sender">
            <strong>Gleit AI Heizlast</strong>
            <span>Automatische Plananalyse und vereinfachte Heizlastberechnung</span>
          </div>
          <div className="heat-cover-title">
            <p>Heizlastberechnung nach NA DIN EN 12831-1:2020</p>
            <h1>{projectName}</h1>
          </div>
          <div className="heat-cover-object">
            <span>Objekt</span>
            <strong>{optionalText(building.customer || projectName)}</strong>
            <p>{optionalText(objectAddress)}</p>
            <p>Ansprechpartner: {optionalText(building.contact_person)}</p>
          </div>
          <div className="heat-disclaimer">
            <h2>Haftungsausschluss</h2>
            <p>
              Diese Berechnung wurde auf Basis der erkannten Planinformationen und der eingegebenen Parameter erstellt.
              Die ausführende Firma ist verpflichtet, Maße, Bauteile, U-Werte und Randbedingungen vor Ausführung zu prüfen.
            </p>
            <div className="heat-signature-line">Ort, Datum, Unterschrift</div>
          </div>
          {notes.length ? (
            <div className="heat-print-notes">
              {notes.slice(0, 4).map((note, index) => (
                <p key={`${note}-${index}`}>{note}</p>
              ))}
            </div>
          ) : null}
        </article>

        <article className="heat-print-page">
          {pageHeader(project, "G1", "Allgemeine Gebäudedaten", "Seite G1")}
          <div className="heat-print-section-title">Allgemeine Gebäudedaten</div>
          <div className="heat-print-grid">
            <div className="heat-print-block">
              <h3>Geometrie</h3>
              <FieldTable
                rows={[
                  ["Länge", optionalNumber(building.building_length_m, 2, "m"), "l_build"],
                  ["Breite", optionalNumber(building.building_width_m, 2, "m"), "b_build"],
                  ["Höhe", optionalNumber(building.building_height_m, 2, "m"), "h_build"],
                  ["Anzahl Geschosse", optionalNumber(building.number_of_storeys, 0), "-"],
                  ["Nettogrundfläche", optionalNumber(summary.area_m2, 0, "m2"), "A_NGF"],
                  ["Grundfläche", optionalNumber(building.gross_floor_area_m2, 2, "m2"), "A_build"],
                  ["Hüllfläche", optionalNumber(summary.envelope_area_m2, 2, "m2"), "A_env"],
                  ["Bruttovolumen", optionalNumber(summary.external_volume_m3, 2, "m3"), "V_e"],
                  ["Innenvolumen", optionalNumber(summary.internal_volume_m3, 2, "m3"), "V_i"],
                ]}
              />
            </div>
            <div className="heat-print-block">
              <h3>Wärmebrücken und Speicher</h3>
              <FieldTable
                rows={[
                  ["pauschaler Wärmebrückenzuschlag", optionalNumber(building.thermal_bridge_u, 2, "W/(m2K)"), "Delta U_TB"],
                  ["Wärmespeicherkapazität", optionalNumber(building.thermal_capacity_wh_m3k, 1, "Wh/(m3K)"), "c_eff"],
                  ["Wärmeverlustkoeffizient", optionalNumber(summary.heat_loss_coefficient_wk, 0, "W/K"), "H"],
                  ["Zeitkonstante Gebäude", optionalNumber(timeConstant, 1, "h"), "tau"],
                ]}
              />
            </div>
            <div className="heat-print-block">
              <h3>Lüftung</h3>
              <FieldTable
                rows={[
                  ["Lüftungswärmeverlust", building.ventilation_enabled ? "aktiv" : "deaktiviert", ""],
                  ["Anforderung Luftdichtheit", optionLabel(AIR_TIGHTNESS_OPTIONS, building.air_tightness || 2), "Kategorie"],
                  ["Kennwert Durchlässigkeit", optionalNumber(building.n50_h, 1, "h-1"), "n50"],
                  ["Abschirmung", optionalNumber(building.shielding_coefficient, 2), "e"],
                  ["Höhenkorrektur", optionalNumber(building.height_correction, 2), "epsilon"],
                ]}
              />
            </div>
            <div className="heat-print-block">
              <h3>Klimadaten</h3>
              <FieldTable
                rows={[
                  ["PLZ/Referenzort", optionalText([building.postal_code, building.city].filter(Boolean).join(" ")), ""],
                  ["Norm-Innentemperatur", optionalNumber(building.design_inside_temperature_c, 1, "C"), "theta_int"],
                  ["Norm-Außentemperatur", optionalNumber(building.outside_temperature_c, 1, "C"), "theta_e"],
                  ["Jahresmittel Außentemperatur", optionalNumber(building.annual_mean_temperature_c, 1, "C"), "theta_e,m"],
                  ["Heizperiodenmittel", optionalNumber(building.heating_period_mean_temperature_c, 1, "C"), ""],
                  ["Klimazone", optionalText(building.climate_zone), ""],
                  ["Höhe Referenzort", optionalNumber(building.climate_altitude_m, 0, "m"), ""],
                ]}
              />
            </div>
            <div className="heat-print-block">
              <h3>Erdreich</h3>
              <FieldTable
                rows={[
                  ["Tiefe Bodenplatte", optionalNumber(building.ground_depth_m, 2, "m"), "z"],
                  ["Grundwassertiefe", optionalNumber(building.groundwater_depth_m, 2, "m"), ""],
                  ["Erdreichberührter Umfang", optionalNumber(building.ground_perimeter_m, 2, "m"), "P"],
                  ["Faktor Grundwasser", optionalNumber(building.groundwater_factor, 2), "f_GW"],
                  ["Faktor per. Schwankung", optionalNumber(building.ground_annual_variation_factor, 2), "f_theta,ann"],
                ]}
              />
            </div>
          </div>
        </article>

        {rooms.map((room, index) => {
          const sourceRoom = sourceRooms.get(room.room_id) || {};
          return (
            <article key={`${room.room_id}-print`} className="heat-print-page">
              {pageHeader(project, "R", "Raumheizlast", `R ${sourceRoom.room_number || room.room_number || index + 1}`)}
              <div className="heat-print-room-head">
                <div>
                  <span>Geschoss</span>
                  <strong>{optionalText(room.floor)}</strong>
                </div>
                <div>
                  <span>Raum-Nr.</span>
                  <strong>{optionalText(room.room_number)}</strong>
                </div>
                <div>
                  <span>Bez.</span>
                  <strong>{optionalText(room.name)}</strong>
                </div>
                <div>
                  <span>DIN Raumtyp</span>
                  <strong>{optionLabel(API_ROOM_TYPES, sourceRoom.api_room_type || 5)}</strong>
                </div>
              </div>

              <div className="heat-print-grid two">
                <div className="heat-print-block">
                  <h3>Abmessungen</h3>
                  <FieldTable
                    rows={[
                      ["Raumbreite", optionalNumber(sourceRoom.width_m, 2, "m"), "b_i"],
                      ["Raumlänge", optionalNumber(sourceRoom.length_m, 2, "m"), "l_i"],
                      ["Raumfläche", optionalNumber(sourceRoom.area_m2, 2, "m2"), "A_NGF,i"],
                      ["Raumhöhe", optionalNumber(sourceRoom.height_m, 2, "m"), "h_i"],
                      ["Raumvolumen", optionalNumber(sourceRoom.volume_m3, 2, "m3"), "V_i"],
                      ["Außenwände", optionalNumber(sourceRoom.number_of_exterior_walls, 0), ""],
                      ["Innenwände", optionalNumber(sourceRoom.number_of_interior_walls, 0), ""],
                    ]}
                  />
                </div>
                <div className="heat-print-block">
                  <h3>Lüftung und Randbedingungen</h3>
                  <FieldTable
                    rows={[
                      ["Norm-Innentemperatur", optionalNumber(room.indoor_temperature_c, 1, "C"), "theta_int,i"],
                      ["Mindestaußenluftwechsel", optionalNumber(sourceRoom.min_air_change_h, 2, "h-1"), "n_min,i"],
                      ["Mindestaußenluftvolumenstrom", optionalNumber(room.ventilation?.minimum_flow_m3h, 1, "m3/h"), "q_v,min,i"],
                      ["Zuluftvolumenstrom", optionalNumber(sourceRoom.mechanical_supply_m3h, 1, "m3/h"), "q_v,sup,i"],
                      ["Abluftvolumenstrom", optionalNumber(sourceRoom.mechanical_exhaust_m3h, 1, "m3/h"), "q_v,exh,i"],
                      ["Boden grenzt an", optionLabel(FLOOR_ADJACENCIES, sourceRoom.floor_adjacency), ""],
                      ["Decke grenzt an", optionLabel(CEILING_ADJACENCIES, sourceRoom.ceiling_adjacency), ""],
                    ]}
                  />
                </div>
              </div>

              <table className="heat-print-table heat-component-table">
                <thead>
                  <tr>
                    <th>Orient.</th>
                    <th>Bauteil</th>
                    <th>Breite</th>
                    <th>Höhe/Länge</th>
                    <th>Brutto</th>
                    <th>Abzug</th>
                    <th>Fläche</th>
                    <th>grenzt an</th>
                    <th>Temp.</th>
                    <th>f</th>
                    <th>U</th>
                    <th>DeltaU</th>
                    <th>U korr.</th>
                    <th>Phi_T</th>
                  </tr>
                </thead>
                <tbody>
                  {(room.components || []).map((component, componentIndex) => (
                    <tr key={`${room.room_id}-component-${component.component_id || componentIndex}`}>
                      <td>{optionalText(component.orientation)}</td>
                      <td>{optionalText(component.type || component.label)}</td>
                      <td>{optionalNumber(component.width_m, 2)}</td>
                      <td>{optionalNumber(component.height_m, 2)}</td>
                      <td>{optionalNumber(component.gross_area_m2 ?? component.area_m2, 1)}</td>
                      <td>{optionalNumber(component.deduction_area_m2, 1)}</td>
                      <td>{optionalNumber(component.area_m2, 1)}</td>
                      <td>{boundaryShort(component.boundary)}</td>
                      <td>{optionalNumber(component.adjacent_temperature_c, 1)}</td>
                      <td>{optionalNumber(component.temperature_factor, 2)}</td>
                      <td>{optionalNumber(component.u_value, 2)}</td>
                      <td>{optionalNumber(component.thermal_bridge_u, 2)}</td>
                      <td>{optionalNumber(component.corrected_u_w_m2k, 2)}</td>
                      <td>{optionalWatts(component.heat_loss_w)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              <div className="heat-print-result-box">
                <FieldTable
                  rows={[
                    ["Standard-Transmissionswärmeverlust", optionalWatts(room.transmission_w), "Phi_T,stand,i"],
                    ["Standard-Lüftungswärmeverlust", optionalWatts(room.ventilation?.heat_loss_w), "Phi_V,stand,i"],
                    ["Standardheizlast", optionalWatts(room.standard_heat_load_w), "Phi_stand,i"],
                    ["Aufheizzuschlag", optionalWatts(room.additional_heatup_w), "Phi_hu,i"],
                    ["Normheizlast", optionalWatts(room.norm_heat_load_w), "Phi_HL,i"],
                    ["spez. Wert Fläche", `${formatNumber(room.specific_w_m2, 0)} W/m2`, "phi_HL,i"],
                    ["spez. Wert Volumen", `${formatNumber(room.specific_w_m3, 0)} W/m3`, "phi_HL,i"],
                  ]}
                />
              </div>
            </article>
          );
        })}

        <article className="heat-print-page">
          {pageHeader(project, "G2", "Zusammenstellung Gebäude", "Seite G2")}
          <div className="heat-print-section-title">Ergebnis Zusammenstellung Gebäude</div>
          <div className="heat-print-grid two">
            <div className="heat-print-block">
              <h3>Gebäudedaten</h3>
              <FieldTable
                rows={[
                  ["Nettogrundfläche", optionalNumber(summary.area_m2, 0, "m2"), "A_NGF"],
                  ["Bruttovolumen", optionalNumber(summary.external_volume_m3, 0, "m3"), "V_e"],
                  ["Hüllfläche", optionalNumber(summary.envelope_area_m2, 0, "m2"), "A_env"],
                ]}
              />
            </div>
            <div className="heat-print-block">
              <h3>Wärmeverlustkoeffizienten</h3>
              <FieldTable
                rows={[
                  ["Transmission", optionalNumber(summary.transmission_coefficient_wk, 0, "W/K"), "Summe H_T"],
                  ["Lüftung", optionalNumber(summary.ventilation_coefficient_wk, 0, "W/K"), "Summe H_V"],
                  ["Summe", optionalNumber(summary.heat_loss_coefficient_wk, 0, "W/K"), "Summe H"],
                ]}
              />
            </div>
            <div className="heat-print-block">
              <h3>Wärmeverluste</h3>
              <FieldTable
                rows={[
                  ["Transmission an Außenluft", optionalWatts(byBoundary.outside), "Summe Phi_T,ie"],
                  ["an unbeheizte Bereiche", optionalWatts(byBoundary.unheated), "Summe Phi_T,iae"],
                  ["an beheizte Bereiche", optionalWatts(byBoundary.heated), "Summe Phi_T,ij"],
                  ["an Erdreich", optionalWatts(byBoundary.ground), "Summe Phi_T,ig"],
                  ["Summe Transmission", optionalWatts(summary.transmission_w), "Summe Phi_T"],
                  ["Summe Lüftung", optionalWatts(summary.ventilation_w), "Summe Phi_V"],
                ]}
              />
            </div>
            <div className="heat-print-block heat-print-final">
              <h3>Heizlast</h3>
              <FieldTable
                rows={[
                  ["Standard-Heizlast", optionalWatts(summary.standard_heat_load_w), "Phi_stand"],
                  ["Zuschlag", optionalWatts(summary.additional_heatup_w), "Phi_zuschl"],
                  ["Norm-Heizlast", optionalWatts(summary.norm_heat_load_w), "Phi_HL"],
                  ["spez. Wert Fläche", `${formatNumber(summary.specific_w_m2, 0)} W/m2`, "phi_HL"],
                  ["spez. Wert Volumen", `${formatNumber(summary.specific_w_m3, 0)} W/m3`, "phi_HL"],
                ]}
              />
            </div>
          </div>

          <table className="heat-print-table heat-room-summary-table">
            <thead>
              <tr>
                <th>Raum</th>
                <th>Fläche</th>
                <th>Volumen</th>
                <th>Temp.</th>
                <th>Phi_T</th>
                <th>Phi_V</th>
                <th>Phi_HL</th>
                <th>W/m2</th>
              </tr>
            </thead>
            <tbody>
              {rooms.map((room) => {
                const sourceRoom = sourceRooms.get(room.room_id) || {};
                return (
                  <tr key={`${room.room_id}-summary`}>
                    <td>{room.floor ? `${room.floor} - ` : ""}{room.name}</td>
                    <td>{optionalNumber(sourceRoom.area_m2, 1)}</td>
                    <td>{optionalNumber(sourceRoom.volume_m3, 1)}</td>
                    <td>{optionalNumber(room.indoor_temperature_c, 1)}</td>
                    <td>{optionalWatts(room.transmission_w)}</td>
                    <td>{optionalWatts(room.ventilation?.heat_loss_w)}</td>
                    <td>{optionalWatts(room.norm_heat_load_w)}</td>
                    <td>{formatNumber(room.specific_w_m2, 0)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </article>
      </div>
    </Section>
  );
}

function CalculationReport({ project }) {
  const calculation = project.calculation || {};
  const summary = calculation.summary || {};
  const outsideTemperature = project.building?.outside_temperature_c ?? 0;
  const notes = project.extraction?.notes || [];

  return (
    <Section title="Berechnung und Ausdruck" className="heat-print-area">
      {notes.length ? (
        <div className="heat-note-list">
          {notes.map((note, index) => (
            <p key={`${note}-${index}`}>{note}</p>
          ))}
        </div>
      ) : null}

      <div className="heat-summary-grid">
        <div>
          <span>Norm-Heizlast</span>
          <strong>{formatWatts(summary.norm_heat_load_w)}</strong>
        </div>
        <div>
          <span>Transmission</span>
          <strong>{formatWatts(summary.transmission_w)}</strong>
        </div>
        <div>
          <span>Lüftung</span>
          <strong>{formatWatts(summary.ventilation_w)}</strong>
        </div>
        <div>
          <span>Aufheizen</span>
          <strong>{formatWatts(summary.additional_heatup_w)}</strong>
        </div>
        <div>
          <span>Spezifisch</span>
          <strong>{formatNumber(summary.specific_w_m2)} W/m2</strong>
        </div>
      </div>

      <div className="heat-report-table">
        <div className="heat-report-head">
          <span>Raum</span>
          <span>Phi_T</span>
          <span>Phi_V</span>
          <span>Phi_HL</span>
          <span>spez.</span>
        </div>
        {(calculation.rooms || []).map((room) => (
          <div key={room.room_id} className="heat-report-row">
            <span>{room.floor ? `${room.floor} - ` : ""}{room.name}</span>
            <span>{formatWatts(room.transmission_w)}</span>
            <span>{formatWatts(room.ventilation?.heat_loss_w)}</span>
            <span>{formatWatts(room.norm_heat_load_w)}</span>
            <span>{formatNumber(room.specific_w_m2)} W/m2</span>
          </div>
        ))}
        {!calculation.rooms?.length ? (
          <div className="heat-report-row">
            <span>Keine Räume für die Berechnung vorhanden.</span>
            <span>0 W</span>
            <span>0 W</span>
            <span>0 W</span>
            <span>0,0 W/m2</span>
          </div>
        ) : null}
      </div>

      <div className="heat-calculation-steps">
        {(calculation.rooms || []).map((room) => (
          <article key={`${room.room_id}-steps`} className="heat-calc-room">
            <h3>{room.floor ? `${room.floor} - ` : ""}{room.name}</h3>
            <p>
              Raumtemperatur {formatNumber(room.indoor_temperature_c)} C,
              Norm-Außentemperatur {formatNumber(outsideTemperature)} C
            </p>
            <div className="heat-step-list">
              {(room.components || []).map((component, index) => (
                <div key={`${room.room_id}-${component.component_id || index}`} className="heat-step">
                  <strong>{component.label || "Bauteil"}</strong>
                  <code>
                    Phi_T,k = {formatNumber(component.area_m2, 2)} m2 * {formatNumber(component.corrected_u_w_m2k, 2)} W/m2K * {formatNumber(component.temperature_factor, 3)} * ({formatNumber(room.indoor_temperature_c)} - {formatNumber(outsideTemperature)}) K = {formatWatts(component.heat_loss_w)}
                  </code>
                </div>
              ))}
              {!room.components?.length ? (
                <div className="heat-step">
                  <strong>Keine Bauteile</strong>
                  <code>Phi_T = 0 W, weil für diesen Raum keine Bauteilflächen vorliegen.</code>
                </div>
              ) : null}
              <div className="heat-step">
                <strong>Lüftung</strong>
                <code>
                  {room.ventilation?.enabled
                    ? `Phi_V = 0,34 * ${formatNumber(room.ventilation.thermal_flow_m3h, 2)} m3/h * (${formatNumber(room.indoor_temperature_c)} - ${formatNumber(outsideTemperature)}) K = ${formatWatts(room.ventilation.heat_loss_w)}`
                    : "Phi_V = 0 W, Lüftungswärmeverlust deaktiviert"}
                </code>
              </div>
              <div className="heat-step total">
                <strong>Raum-Heizlast</strong>
                <code>{roomHeatLoadFormula(room)}</code>
              </div>
            </div>
          </article>
        ))}
      </div>
    </Section>
  );
}

export function HeatLoadWorkspace({ user, profile, onLogout }) {
  const [projects, setProjects] = useState([]);
  const [activeId, setActiveId] = useState("");
  const [project, setProject] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [modelOptions, setModelOptions] = useState([]);
  const [selectedModel, setSelectedModel] = useState("");
  const [modelsLoading, setModelsLoading] = useState(true);
  const [error, setError] = useState("");
  const planFileInputRef = useRef(null);

  const roomResults = useMemo(() => {
    const results = project?.calculation?.rooms || [];
    return new Map(results.map((result) => [result.room_id, result]));
  }, [project]);
  const groupedModelOptions = useMemo(
    () =>
      HEATLOAD_MODEL_TIER_ORDER.map((tier) => ({
        tier,
        label: HEATLOAD_MODEL_TIER_LABELS[tier],
        models: modelOptions.filter((model) => heatLoadModelTier(model) === tier),
      })).filter((group) => group.models.length),
    [modelOptions],
  );

  function applyProject(nextProject, models = modelOptions, fallback = selectedModel) {
    setProject(nextProject);
    if (nextProject) {
      setSelectedModel(preferredHeatLoadModel(models, nextProject.selected_model || fallback));
    }
  }

  async function loadHeatLoadModels() {
    setModelsLoading(true);
    try {
      const payload = await api.models();
      const nextModels = payload.models || [];
      setModelOptions(nextModels);
      setSelectedModel((current) => preferredHeatLoadModel(nextModels, current || payload.selected || ""));
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setModelsLoading(false);
    }
  }

  async function loadProjects(preferredId = "") {
    setLoading(true);
    setError("");
    try {
      const payload = await api.heatLoadProjects();
      const nextProjects = payload.projects || [];
      setProjects(nextProjects);
      const nextId = preferredId || nextProjects[0]?.id || "";
      setActiveId(nextId);
      if (nextId) {
        const detail = await api.heatLoadProject(nextId);
        applyProject(detail.project);
      } else {
        applyProject(null);
      }
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadProjects();
    loadHeatLoadModels();
  }, []);

  async function createProject() {
    setError("");
    const payload = await api.createHeatLoadProject("Neue Heizlastberechnung");
    applyProject(payload.project);
    await loadProjects(payload.project.id);
  }

  async function selectProject(projectId) {
    setActiveId(projectId);
    setError("");
    const payload = await api.heatLoadProject(projectId);
    applyProject(payload.project);
  }

  async function persistProject({ reloadList = true } = {}) {
    if (!project) {
      return null;
    }
    setSaving(true);
    setError("");
    try {
      const payload = await api.updateHeatLoadProject(project.id, project);
      applyProject(payload.project);
      if (reloadList) {
        await loadProjects(payload.project.id);
      }
      return payload.project;
    } catch (requestError) {
      setError(requestError.message);
      return null;
    } finally {
      setSaving(false);
    }
  }

  async function saveProject() {
    await persistProject();
  }

  async function deleteProject() {
    if (!project) {
      return;
    }
    const confirmed = window.confirm(`Projekt "${project.title}" wirklich löschen?`);
    if (!confirmed) {
      return;
    }
    setSaving(true);
    setError("");
    try {
      await api.deleteHeatLoadProject(project.id);
      setProject(null);
      await loadProjects();
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setSaving(false);
    }
  }

  async function analyzePlan(files) {
    if (!project || !files.length) {
      return;
    }
    const activeModel = selectedModel || project.selected_model || "";
    setUploading(true);
    setError("");
    setProject({ ...project, selected_model: activeModel });
    try {
      const payload = await api.analyzeHeatLoadPlan(project.id, Array.from(files), activeModel);
      applyProject(payload.project, modelOptions, activeModel);
      await loadProjects(payload.project.id);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setUploading(false);
    }
  }

  function openPlanUpload() {
    if (uploading || !project) {
      return;
    }
    planFileInputRef.current?.click();
  }

  function handlePlanFileChange(event) {
    const files = Array.from(event.target.files || []);
    event.target.value = "";
    analyzePlan(files);
  }

  async function lookupClimateForPostalCode(postalCode) {
    const normalized = normalizedPostalCode(postalCode);
    if (!normalized) {
      return;
    }
    try {
      const payload = await api.heatLoadClimate(normalized);
      const climate = payload.climate || {};
      setProject((currentProject) => {
        if (!currentProject) {
          return currentProject;
        }
        if (normalizedPostalCode(currentProject.building?.postal_code) !== climate.postal_code) {
          return currentProject;
        }
        const nextBuilding = buildingWithClimateData(currentProject.building || {}, climate);
        return withDerivedProjectTitle(currentProject, nextBuilding);
      });
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  function updateRoom(roomId, nextRoom) {
    setProject({
      ...project,
      rooms: (project.rooms || []).map((room) => (room.id === roomId ? nextRoom : room)),
    });
  }

  function addRoom() {
    setProject({
      ...project,
      rooms: [
        ...(project.rooms || []),
        {
          id: `local_${Date.now()}`,
          floor: "",
          room_number: "",
          name: "Neuer Raum",
          api_room_type: 5,
          construction_type: project.building?.construction_type || "massive",
          age_class: project.building?.age_class || 8,
          number_of_exterior_walls: 1,
          number_of_interior_walls: 0,
          floor_adjacency: "heated",
          ceiling_adjacency: "heated",
          indoor_temperature_c: 20,
          area_m2: 0,
          height_m: 2.5,
          volume_m3: 0,
          min_air_change_h: 0.5,
          mechanical_supply_m3h: 0,
          mechanical_exhaust_m3h: 0,
          additional_heatup_w: 0,
          components: [],
        },
      ],
    });
  }

  function removeRoom(roomId) {
    setProject({ ...project, rooms: (project.rooms || []).filter((room) => room.id !== roomId) });
  }

  function changeSelectedModel(modelId) {
    setSelectedModel(modelId);
    if (project) {
      setProject({ ...project, selected_model: modelId });
    }
  }

  async function printCalculation() {
    if (!project || saving) {
      return;
    }
    const printableProject = await persistProject({ reloadList: false });
    if (!printableProject) {
      return;
    }

    const previousTitle = document.title;
    const projectName = printFilePart(printableProject.title || printableProject.building?.project_name, "Projekt");
    const modelName = printFilePart(selectedModel || printableProject.selected_model, "Modell");
    document.title = `Hwb${projectName}${modelName}${printDateStamp()}`;

    const restoreTitle = () => {
      document.title = previousTitle;
    };
    window.addEventListener("afterprint", restoreTitle, { once: true });
    window.setTimeout(() => window.print(), 0);
  }

  return (
    <main className="heat-shell">
      <aside className="heat-sidebar">
        <div className="heat-brand">
          <p className="eyebrow">HEIZLASTBERECHNUNG</p>
          <h1>{user.display_name || user.username || "Benutzer"}</h1>
          <div className="heat-user-meta">
            <span>Benutzer: {user.username}</span>
            <span>Rolle: {roleLabel(user.role)}</span>
          </div>
        </div>

        <button type="button" onClick={createProject}>
          Neues Projekt
        </button>

        <div className="heat-project-list">
          {projects.map((entry) => (
            <button
              type="button"
              key={entry.id}
              className={entry.id === activeId ? "active" : ""}
              onClick={() => selectProject(entry.id)}
            >
              <strong>{entry.title}</strong>
              <span>{entry.room_count} Räume | {formatWatts(entry.norm_heat_load_w)}</span>
            </button>
          ))}
          {!projects.length && !loading ? <p className="muted">Noch kein Heizlast-Projekt vorhanden.</p> : null}
        </div>

        <button type="button" className="secondary-button" onClick={onLogout}>
          Abmelden
        </button>
      </aside>

      <section className="heat-main">
        <header className="heat-toolbar">
          <div>
            <p className="eyebrow">DIN EN 12831 WORKSPACE</p>
            <h2>{project?.title || "Heizlastberechnung"}</h2>
          </div>
          <div className="heat-toolbar-actions">
            <label className="heat-model-field">
              <span>Abfragemodell</span>
              <select
                value={selectedModel}
                onChange={(event) => changeSelectedModel(event.target.value)}
                disabled={modelsLoading || uploading || !modelOptions.length}
              >
                {groupedModelOptions.map((group) => (
                  <optgroup key={group.tier} label={group.label}>
                    {group.models.map((model) => (
                      <option key={model.id} value={model.id}>
                        {model.label || model.id}
                      </option>
                    ))}
                  </optgroup>
                ))}
                {!modelOptions.length && selectedModel ? <option value={selectedModel}>{selectedModel}</option> : null}
              </select>
            </label>
            <button
              type="button"
              className={`heat-file-button${uploading ? " loading" : ""}`}
              onClick={openPlanUpload}
              disabled={uploading || !project}
            >
              <span className="heat-file-icon" aria-hidden="true">{uploading ? "..." : "PDF"}</span>
              <span>{uploading ? "Analyse läuft..." : "Bauplan analysieren"}</span>
            </button>
            <input
              ref={planFileInputRef}
              className="heat-file-input"
              type="file"
              multiple
              accept=".pdf,.png,.jpg,.jpeg,.webp"
              onChange={handlePlanFileChange}
            />
            <button type="button" onClick={printCalculation} disabled={!project || saving}>
              Berechnung drucken
            </button>
            <button type="button" onClick={saveProject} disabled={!project || saving}>
              {saving ? "Speichert..." : "Berechnung speichern"}
            </button>
            <button type="button" className="danger-button" onClick={deleteProject} disabled={!project || saving}>
              Projekt löschen
            </button>
          </div>
        </header>

        {error ? <p className="error-text">{error}</p> : null}
        {loading ? <p className="muted">Lade Heizlast-Projekte...</p> : null}

        {!loading && !project ? (
          <div className="empty-state">
            <p>Lege ein Projekt an, lade einen Bauplan hoch und prüfe danach die automatisch ausgefüllten Werte.</p>
          </div>
        ) : null}

        {project ? (
          <>
            <ExtendedBuildingForm project={project} onChange={setProject} onPostalCodeLookup={lookupClimateForPostalCode} />
            <ContextPanel project={project} onChange={setProject} />

            <Section
              title="Räume und Bauteile"
              actions={
                <button type="button" className="secondary-button" onClick={addRoom}>
                  Raum hinzufügen
                </button>
              }
            >
              <div className="heat-room-list">
                {(project.rooms || []).map((room) => (
                  <RoomEditor
                    key={room.id}
                    room={room}
                    result={roomResults.get(room.id)}
                    onChange={(nextRoom) => updateRoom(room.id, nextRoom)}
                    onDelete={() => removeRoom(room.id)}
                  />
                ))}
                {!project.rooms?.length ? <p className="muted">Noch keine Räume erkannt oder angelegt.</p> : null}
              </div>
            </Section>

            <StructuredCalculationReport project={project} />
          </>
        ) : null}
      </section>
    </main>
  );
}
