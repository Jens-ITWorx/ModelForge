import { useEffect, useState } from "react";
import { api, operatorCredentialReference, operatorSessionVersion } from "../lib/api";
import type { ModelSummary, ModelUpdateNotice } from "../types";

export function ModelUpdateAttention({ models, onOpen }: { models: ModelSummary[]; onOpen: () => void }) {
  const [notices, setNotices] = useState<ModelUpdateNotice[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  useEffect(() => {
    let active = true;
    let busy = false;
    const version = operatorSessionVersion();
    const current = () => active && version === operatorSessionVersion();
    async function refresh() {
      if (!current() || busy || !operatorCredentialReference()) return;
      busy = true;
      try {
        const result = await api.modelUpdateNotices();
        if (!Array.isArray(result)) throw new Error("Invalid notice response");
        if (current()) {
          setNotices(result.filter((notice) => notice.status === "new").slice(0, 3));
          setLoaded(true); setUnavailable(false);
        }
      } catch {
        if (current()) setUnavailable(true);
      } finally { busy = false; }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 60000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);
  return <section className="panel model-update-attention" aria-labelledby="recent-model-updates">
    <h2 id="recent-model-updates">Recente modelupdates</h2>
    {unavailable ? <p role="status">Update-inbox niet beschikbaar. Eerder ontvangen meldingen kunnen verouderd zijn.</p>
      : !loaded ? <p role="status">Meldingen over modelversies laden…</p>
      : !notices.length ? <p>Geen openstaande meldingen in recente updates. Bekijk de inbox voor de controlestatus en de geschiedenis.</p>
      : <p>Er zijn gewijzigde modelversies om te beoordelen voor je gekozen modellen.</p>}
    {notices.length ? <ul>{notices.map((notice) => <li key={notice.id}>
      {models.find((model) => model.id === notice.model_id)?.display_name ?? notice.model_id}
      {" · "}<code>{notice.candidate_commit_sha.slice(0, 12)}</code>
    </li>)}</ul> : null}
    <button onClick={onOpen}>Update-inbox openen</button>
  </section>;
}
