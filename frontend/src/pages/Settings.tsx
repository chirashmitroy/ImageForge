import { useMemo, useState } from "react";
import { ErrorBox, Loading, PageHead } from "../components/common";
import { Icon } from "../components/icons";
import { useConfirm, useToast } from "../hooks/ui";
import { useApi } from "../hooks/useApi";
import { api } from "../services/api";
import { bytes } from "../services/format";
import type { SettingSpec, SettingValue } from "../types";

function Field({ spec, value, onChange }: { spec: SettingSpec; value: SettingValue; onChange: (v: SettingValue) => void }) {
  const id = `s-${spec.key}`;
  if (spec.type === "bool") {
    return (
      <div className="field">
        <label className="check" htmlFor={id}><input id={id} type="checkbox" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />{spec.label}</label>
        {spec.help && <span className="help">{spec.help}</span>}
      </div>
    );
  }
  return (
    <div className="field">
      <label htmlFor={id}>{spec.label}</label>
      {spec.type === "select" ? (
        <select id={id} className="select" value={String(value)} onChange={(e) => onChange(e.target.value)}>
          {spec.options!.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
      ) : spec.type === "int" ? (
        <input id={id} className="input" type="number" min={spec.min ?? undefined} max={spec.max ?? undefined} value={Number(value)}
          onChange={(e) => onChange(e.target.value === "" ? 0 : Number(e.target.value))} style={{ maxWidth: 200 }} />
      ) : (
        <input id={id} className="input" value={String(value)} onChange={(e) => onChange(e.target.value)} spellCheck={false} />
      )}
      {spec.help && <span className="help">{spec.help}</span>}
    </div>
  );
}

export default function Settings() {
  const toast = useToast();
  const confirm = useConfirm();
  const settings = useApi(() => api.settings(), [], { live: false });
  const status = useApi(() => api.status(), []);
  const model = useApi(() => api.modelStatus(), []);
  const [tab, setTab] = useState("general");
  const [draft, setDraft] = useState<Record<string, SettingValue>>({});
  const [saving, setSaving] = useState(false);

  const data = settings.data;
  const dirty = useMemo(() => (data ? Object.keys(draft).filter((k) => draft[k] !== data.values[k]) : []), [draft, data]);

  if (settings.loading && !data) return <div className="page"><PageHead title="Settings" /><Loading /></div>;
  if (!data) return <div className="page"><PageHead title="Settings" /><ErrorBox message={settings.error ?? "Could not load settings"} onRetry={() => void settings.reload()} /></div>;

  const value = (k: string) => (k in draft ? draft[k] : data.values[k]);
  const set = (k: string, v: SettingValue) => setDraft((d) => ({ ...d, [k]: v }));
  const specs = data.schema.filter((s) => s.group === tab);

  const save = async () => {
    setSaving(true);
    try {
      await api.saveSettings(Object.fromEntries(dirty.map((k) => [k, draft[k]])));
      setDraft({});
      await settings.reload();
      void model.reload();
      toast("Settings saved", "success");
    } catch (e) { toast(e instanceof Error ? e.message : "Could not save settings", "error"); } finally { setSaving(false); }
  };
  const reset = async () => {
    if (!(await confirm({ title: "Reset all settings?", message: "Every option returns to its default value. Your images and projects are not affected.", confirmLabel: "Reset", danger: true }))) return;
    try { await api.resetSettings(); setDraft({}); await settings.reload(); void model.reload(); toast("Settings reset", "success"); } catch (e) { toast(e instanceof Error ? e.message : "Reset failed", "error"); }
  };

  const m = model.data;
  const st = status.data;

  return (
    <div className="page">
      <PageHead title="Settings" sub="Everything is configurable here; no files to edit.">
        <button className="btn ghost" onClick={() => void reset()}>Reset to defaults</button>
        <button className="btn" disabled={dirty.length === 0} onClick={() => setDraft({})}>Discard</button>
        <button className="btn primary" disabled={dirty.length === 0 || saving} onClick={() => void save()}>{saving ? <span className="spinner" /> : <Icon name="check" />}Save{dirty.length ? ` (${dirty.length})` : ""}</button>
      </PageHead>

      <div className="tabs" role="tablist">
        {data.groups.map((g) => <button key={g.id} className={tab === g.id ? "on" : ""} onClick={() => setTab(g.id)} role="tab" aria-selected={tab === g.id}>{g.label}{data.schema.some((s) => s.group === g.id && dirty.includes(s.key)) ? " •" : ""}</button>)}
      </div>

      <div className="grid two" style={{ alignItems: "start" }}>
        <section className="card stack">
          {specs.length === 0 && <div className="muted">Nothing to configure here. See the details on the right.</div>}
          {specs.map((s) => <Field key={s.key} spec={s} value={value(s.key)} onChange={(v) => set(s.key, v)} />)}
        </section>

        <div className="stack">
          {(tab === "ai" || tab === "gpu" || tab === "bg") && (
            <section className="card stack">
              <h2>Model status</h2>
              {!m ? <Loading /> : (
                <>
                  <dl className="kv">
                    <dt>State</dt><dd>{m.loaded ? <span className="badge green">Loaded</span> : <span className="badge">Idle</span>}</dd>
                    {m.loaded && <><dt>Model</dt><dd>{m.model} ({m.engine})</dd><dt>Running on</dt><dd><strong>{m.provider === "CUDAExecutionProvider" ? "GPU (CUDA)" : "CPU"}</strong> · loaded in {((m.load_ms ?? 0) / 1000).toFixed(1)} s</dd></>}
                    <dt>BRIA file</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{m.model_file ?? "not found"}</dd>
                    <dt>Providers</dt><dd>{m.available_providers.join(", ") || "onnxruntime not installed"}</dd>
                    <dt>GPU</dt><dd>{st?.gpu ? `${st.gpu.name} · ${(st.gpu.vram_total_mb / 1024).toFixed(0)} GB` : "No NVIDIA GPU detected"}</dd>
                  </dl>
                  {m.warning && <div className="alert warn">{m.warning}</div>}
                  {m.problem && <div className="alert error">{m.problem}</div>}
                  {dirty.some((k) => k.startsWith("ai.") || k.startsWith("gpu.")) && <div className="alert info small">Save your changes; the model reloads automatically on the next job.</div>}
                  <div className="row gap">
                    <button className="btn" onClick={async () => { try { await api.loadModel(); toast("Model loaded", "success"); } catch (e) { toast(e instanceof Error ? e.message : "Load failed", "error"); } void model.reload(); }}>Load model now</button>
                    <button className="btn ghost" disabled={!m.loaded} onClick={async () => { await api.unloadModel(); toast("Model unloaded; GPU memory released", "success"); void model.reload(); }}>Unload</button>
                  </div>
                </>
              )}
            </section>
          )}

          {tab === "storage" && st && (
            <section className="card stack">
              <h2>Disk usage</h2>
              <dl className="kv">
                <dt>Originals</dt><dd>{bytes(st.storage.originals)}</dd>
                <dt>Processed</dt><dd>{bytes(st.storage.processed)}</dd>
                <dt>Thumbnails</dt><dd>{bytes(st.storage.thumbnails)}</dd>
                <dt>Preview cache</dt><dd>{bytes(st.storage.cache)}</dd>
                <dt>Exports</dt><dd>{bytes(st.storage.exports)}</dd>
                <dt>Data folder</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{st.data_dir}</dd>
              </dl>
              <div className="row gap wrap">
                {["data", "originals", "processed", "exports", "models", "logs"].map((w) => (
                  <button key={w} className="btn sm" onClick={() => api.openFolder(w).catch((e) => toast(e.message, "error"))}><Icon name="open" size={14} />{w}</button>
                ))}
                <button className="btn sm danger" onClick={async () => { const r = await api.clearCache(); toast(`Cleared ${r.removed} cached files`, "success"); void status.reload(); }}>Clear preview cache</button>
              </div>
            </section>
          )}

          {tab === "privacy" && (
            <section className="card stack">
              <h2>What stays on this computer</h2>
              <p className="muted">Background removal and every stored file are local. ImageForge never uploads images to AI or cloud services.</p>
              <p className="muted">Internet access is used only to read the page URLs you enter and to download the images you choose. The app listens on 127.0.0.1 only, and rejects requests from other websites.</p>
              <p className="muted">It does not bypass logins, paywalls or anti-bot protection. Respect each site's terms and image copyright. BRIA RMBG-2.0 has its own license terms; check them before commercial use.</p>
            </section>
          )}

          {tab === "extraction" && (
            <section className="card stack">
              <h2>How ranking works</h2>
              <p className="muted">Every candidate is measured by downloading its header, so dimensions are real, not guessed from the URL. Resolution is the strongest factor; location on the page, logo/icon hints, extreme aspect ratios, duplicates and tiny files adjust the score. You can always override the choice.</p>
            </section>
          )}

          {tab === "advanced" && st && (
            <section className="card">
              <h2 style={{ marginBottom: 8 }}>About</h2>
              <dl className="kv">
                <dt>Version</dt><dd>{st.app} {st.version}</dd><dt>Python</dt><dd>{st.python}</dd><dt>Platform</dt><dd>{st.platform}</dd>
                <dt>Models folder</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{st.models_dir}</dd>
              </dl>
            </section>
          )}
        </div>
      </div>
    </div>
  );
}
