import { useEffect, useMemo, useState } from "react";
import { api } from "./api";

const COMPONENT_TYPES = ["AW", "AF", "AT", "DA", "DE", "FB", "BE", "IW", "IT"];
const BOUNDARIES = ["outside", "unheated", "heated", "ground"];
const ROLE_LABELS = {
  owner: "Owner",
  employer: "Arbeitgeber",
  heizlast: "Heizlastberechnung",
};
const HEATLOAD_MODEL_PREFERENCES = [
  "gemini-3.1-pro-preview",
  "claude-opus-4-6",
  "gpt-5.2",
  "gpt-5.4",
  "gpt-5.5",
  "gpt-4o",
];

function roleLabel(role) {
  return ROLE_LABELS[role] || role || "Unbekannt";
}

function preferredHeatLoadModel(models, fallback = "") {
  const ids = new Set(models.map((model) => model.id));
  if (fallback && ids.has(fallback)) {
    return fallback;
  }
  const preferred = HEATLOAD_MODEL_PREFERENCES.find((modelId) => ids.has(modelId));
  if (preferred) {
    return preferred;
  }
  return models[0]?.id || fallback || "";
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

function BuildingForm({ project, onChange }) {
  const building = project.building || {};

  function update(key, value) {
    onChange({ ...project, building: { ...building, [key]: value } });
  }

  return (
    <Section title="Gebaeudedaten">
      <div className="heat-form-grid">
        <TextField label="Projekt" value={building.project_name} onChange={(value) => update("project_name", value)} />
        <TextField label="Kunde" value={building.customer} onChange={(value) => update("customer", value)} />
        <TextField label="Adresse" value={building.address} onChange={(value) => update("address", value)} />
        <NumberField label="Aussentemperatur" value={building.outside_temperature_c} unit="C" onChange={(value) => update("outside_temperature_c", value)} />
        <NumberField label="Jahresmittel" value={building.annual_mean_temperature_c} unit="C" onChange={(value) => update("annual_mean_temperature_c", value)} />
        <NumberField label="Waermebrueckenzuschlag" value={building.thermal_bridge_u} unit="W/m2K" onChange={(value) => update("thermal_bridge_u", value)} />
        <NumberField label="n50" value={building.n50_h} unit="1/h" onChange={(value) => update("n50_h", value)} />
        <NumberField label="Abschirmung e" value={building.shielding_coefficient} onChange={(value) => update("shielding_coefficient", value)} />
        <NumberField label="Hoehenkorrektur" value={building.height_correction} onChange={(value) => update("height_correction", value)} />
        <NumberField label="Erdreichfaktor" value={building.ground_reduction_factor} onChange={(value) => update("ground_reduction_factor", value)} />
        <label className="heat-toggle">
          <input
            type="checkbox"
            checked={Boolean(building.ventilation_enabled)}
            onChange={(event) => update("ventilation_enabled", event.target.checked)}
          />
          <span>Lueftungswaermeverlust berechnen</span>
        </label>
      </div>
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
      <NumberField label="Breite" value={component.width_m} unit="m" onChange={(value) => update("width_m", value)} />
      <NumberField label="Hoehe/Laenge" value={component.height_m} unit="m" onChange={(value) => update("height_m", value)} />
      <NumberField label="Flaeche" value={component.area_m2} unit="m2" onChange={(value) => update("area_m2", value)} />
      <NumberField label="Abzug" value={component.deduction_area_m2} unit="m2" onChange={(value) => update("deduction_area_m2", value)} />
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
          width_m: null,
          height_m: null,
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
        <NumberField label="Innentemperatur" value={room.indoor_temperature_c} unit="C" onChange={(value) => update("indoor_temperature_c", value)} />
        <NumberField label="Breite" value={room.width_m} unit="m" onChange={(value) => update("width_m", value)} />
        <NumberField label="Laenge" value={room.length_m} unit="m" onChange={(value) => update("length_m", value)} />
        <NumberField label="Flaeche" value={room.area_m2} unit="m2" onChange={(value) => update("area_m2", value)} />
        <NumberField label="Hoehe" value={room.height_m} unit="m" onChange={(value) => update("height_m", value)} />
        <NumberField label="Volumen" value={room.volume_m3} unit="m3" onChange={(value) => update("volume_m3", value)} />
        <NumberField label="Mindestluftwechsel" value={room.min_air_change_h} unit="1/h" onChange={(value) => update("min_air_change_h", value)} />
      </div>

      <div className="heat-result-strip">
        <span>Transmission {formatWatts(result?.transmission_w)}</span>
        <span>Lueftung {formatWatts(result?.ventilation?.heat_loss_w)}</span>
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
        Bauteil hinzufuegen
      </button>
    </article>
  );
}

function ContextPanel({ project, onChange }) {
  const contextValue = [project.manual_context, project.rag_context].filter((value) => String(value || "").trim()).join("\n\n");

  return (
    <Section title="Zusatzkontext">
      <label className="heat-field full">
        <span>Kontext fuer Bauplananalyse</span>
        <textarea
          rows="7"
          value={contextValue}
          placeholder="Hinweise zu Gebaeude, U-Werten, Norm-Aussentemperatur, Raumhoehen oder Annahmen fuer die Analyse."
          onChange={(event) => onChange({ ...project, manual_context: event.target.value, rag_context: "" })}
        />
      </label>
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
          <span>Lueftung</span>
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
            <span>Keine Raeume fuer die Berechnung vorhanden.</span>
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
              Aussentemperatur {formatNumber(outsideTemperature)} C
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
                  <code>Phi_T = 0 W, weil fuer diesen Raum keine Bauteilflaechen vorliegen.</code>
                </div>
              ) : null}
              <div className="heat-step">
                <strong>Lueftung</strong>
                <code>
                  {room.ventilation?.enabled
                    ? `Phi_V = 0,34 * ${formatNumber(room.ventilation.thermal_flow_m3h, 2)} m3/h * (${formatNumber(room.indoor_temperature_c)} - ${formatNumber(outsideTemperature)}) K = ${formatWatts(room.ventilation.heat_loss_w)}`
                    : "Phi_V = 0 W, Lueftungswaermeverlust deaktiviert"}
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

  const roomResults = useMemo(() => {
    const results = project?.calculation?.rooms || [];
    return new Map(results.map((result) => [result.room_id, result]));
  }, [project]);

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

  async function saveProject() {
    if (!project) {
      return;
    }
    setSaving(true);
    setError("");
    try {
      const payload = await api.updateHeatLoadProject(project.id, project);
      applyProject(payload.project);
      await loadProjects(payload.project.id);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setSaving(false);
    }
  }

  async function deleteProject() {
    if (!project) {
      return;
    }
    const confirmed = window.confirm(`Projekt "${project.title}" wirklich loeschen?`);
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
          indoor_temperature_c: 20,
          area_m2: 0,
          height_m: 2.5,
          volume_m3: 0,
          min_air_change_h: 0.5,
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

  function printCalculation() {
    const previousTitle = document.title;
    const projectName = printFilePart(project?.title || project?.building?.project_name, "Projekt");
    const modelName = printFilePart(selectedModel || project?.selected_model, "Modell");
    document.title = `Hwb${projectName}${modelName}${printDateStamp()}`;

    const restoreTitle = () => {
      document.title = previousTitle;
    };
    window.addEventListener("afterprint", restoreTitle, { once: true });
    window.print();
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
              <span>{entry.room_count} Raeume | {formatWatts(entry.norm_heat_load_w)}</span>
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
                {modelOptions.map((model) => (
                  <option key={model.id} value={model.id}>
                    {model.label || model.id}
                  </option>
                ))}
                {!modelOptions.length && selectedModel ? <option value={selectedModel}>{selectedModel}</option> : null}
              </select>
            </label>
            <label className={`heat-file-button${uploading ? " loading" : ""}`}>
              <span className="heat-file-icon" aria-hidden="true">{uploading ? "..." : "PDF"}</span>
              <span>{uploading ? "Analyse laeuft..." : "Bauplan auslesen"}</span>
              <input
                type="file"
                multiple
                accept=".pdf,.png,.jpg,.jpeg,.webp"
                disabled={uploading || !project}
                onChange={(event) => analyzePlan(event.target.files || [])}
              />
            </label>
            <button type="button" onClick={printCalculation} disabled={!project}>
              Berechnung drucken
            </button>
            <button type="button" onClick={saveProject} disabled={!project || saving}>
              {saving ? "Speichert..." : "Berechnung speichern"}
            </button>
            <button type="button" className="danger-button" onClick={deleteProject} disabled={!project || saving}>
              Projekt loeschen
            </button>
          </div>
        </header>

        {error ? <p className="error-text">{error}</p> : null}
        {loading ? <p className="muted">Lade Heizlast-Projekte...</p> : null}

        {!loading && !project ? (
          <div className="empty-state">
            <p>Lege ein Projekt an, lade einen Bauplan hoch und pruefe danach die automatisch ausgefuellten Werte.</p>
          </div>
        ) : null}

        {project ? (
          <>
            <BuildingForm project={project} onChange={setProject} />
            <ContextPanel project={project} onChange={setProject} />

            <Section
              title="Raeume und Bauteile"
              actions={
                <button type="button" className="secondary-button" onClick={addRoom}>
                  Raum hinzufuegen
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
                {!project.rooms?.length ? <p className="muted">Noch keine Raeume erkannt oder angelegt.</p> : null}
              </div>
            </Section>

            <CalculationReport project={project} />
          </>
        ) : null}
      </section>
    </main>
  );
}
