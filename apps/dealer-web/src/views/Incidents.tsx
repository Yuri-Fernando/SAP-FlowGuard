import { useEffect, useState } from "react";
import type { ViewProps } from "../App";
import { type Errors, type Incident, type Overview, type Page, post, type Stamped, useApi } from "../api";
import { Bars } from "../charts";
import { at, count, duration, label } from "../format";
import { Action, Badge, Block, Card, Drawer, Tile, Timeline } from "../ui";

type Explanation = {
  summary: string;
  hypotheses: { cause: string; evidence: string[] }[];
  unknowns: string[];
  recommended_checks: string[];
  runbook_refs: string[];
  confidence: string;
};
const CONFIDENCE: Record<string, string> = { high: "alta", medium: "média", low: "baixa" };

function Detail({ id, me, scope, changed, close }: { id: string; me: ViewProps["me"]; scope: string; changed: () => void; close: () => void }) {
  const incident = useApi<Incident>(`/incidents/${id}`, scope, 10_000);
  const [help, setHelp] = useState<Explanation | null>(null);
  const [rca, setRca] = useState({ root_cause_code: "", root_cause: "", prevention: "" });
  const canWrite = me.permissions.includes("incident:write");
  const ready = /^[A-Z][A-Z0-9_]{2,39}$/.test(rca.root_cause_code) && rca.root_cause.length >= 10 && rca.prevention.length >= 10;
  const refresh = () => { incident.reload(); changed(); };
  return (
    <Drawer title="Incidente" close={close}>
      <Block of={incident}>
        {(i) => (
          <>
            <p><b>{i.title}</b></p>
            <dl className="facts">
              <dt>Severidade</dt><dd><Badge code={i.severity} /></dd>
              <dt>Estado</dt><dd data-testid="incident-status"><Badge code={i.status} /></dd>
              <dt>Ocorrências</dt><dd>{i.occurrences}, última em {at(i.last_seen_at)}</dd>
              <dt>Responsável</dt><dd>{i.acknowledged_by ?? "ninguém reconheceu ainda"}</dd>
              <dt>Runbook</dt><dd>{i.runbook}</dd>
            </dl>
            <div className="row">
              {canWrite && i.status === "OPEN" && <Action kind="primary" run={() => post(`/incidents/${i.id}/ack`)} done={refresh}>Reconhecer</Action>}
              <Action run={async () => setHelp(await post(`/assistant/incidents/${i.id}/explain`))}>Sugerir diagnóstico</Action>
            </div>
            {help && (
              <div className="note" data-testid="assistant">
                <p><b>Hipóteses</b> (confiança {CONFIDENCE[help.confidence] ?? help.confidence}, exige revisão humana)</p>
                <ul className="checks">{help.hypotheses.map((h) => <li key={h.cause}>{h.cause}: {h.evidence.join("; ")}</li>)}</ul>
                <p><b>O que ainda não se sabe</b></p>
                <ul className="checks">{help.unknowns.map((u) => <li key={u}>{u}</li>)}</ul>
                <p><b>Verificar</b></p>
                <ul className="checks">{help.recommended_checks.map((c) => <li key={c}>{c}</li>)}</ul>
                <p>Gerado por regras, sem modelo de linguagem e sem ferramenta de escrita.</p>
              </div>
            )}
            {i.status === "RESOLVED" ? (
              <>
                <h3>Causa raiz ({i.root_cause_code})</h3><p>{i.root_cause}</p>
                <h3>Prevenção</h3><p>{i.prevention}</p>
              </>
            ) : canWrite && i.status === "ACKNOWLEDGED" && (
              <>
                <h3>Encerrar com causa raiz</h3>
                <form onSubmit={(e) => e.preventDefault()}>
                  <label>Código da causa (maiúsculas, ex.: MASTER_DATA)
                    <input value={rca.root_cause_code} onChange={(e) => setRca({ ...rca, root_cause_code: e.target.value.toUpperCase() })} /></label>
                  <label>Causa raiz <textarea value={rca.root_cause} onChange={(e) => setRca({ ...rca, root_cause: e.target.value })} /></label>
                  <label>Prevenção <textarea value={rca.prevention} onChange={(e) => setRca({ ...rca, prevention: e.target.value })} /></label>
                  <div><Action kind="primary" disabled={!ready} run={() => post(`/incidents/${i.id}/resolve`, rca)} done={refresh}>Resolver</Action></div>
                </form>
              </>
            )}
            <h3>Linha do tempo</h3>
            <Timeline events={i.timeline ?? []} />
          </>
        )}
      </Block>
    </Drawer>
  );
}

export function Incidents({ me, filters, query, scope }: ViewProps) {
  const [status, setStatus] = useState("");
  const [cursors, setCursors] = useState<string[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const dealer = filters.dealer ? `&dealer_id=${filters.dealer}` : "";
  const base = `limit=20${dealer}${status ? `&status=${status}` : ""}`;
  useEffect(() => setCursors([]), [base]);
  const cursor = cursors.at(-1);
  const list = useApi<Page<Incident>>(`/incidents?${base}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`, scope);
  const errors = useApi<Stamped<Errors>>(`/dashboard/errors?${query}`, scope);
  const overview = useApi<Stamped<Overview>>(`/dashboard/overview?${query}`, scope);
  const refresh = () => { list.reload(); errors.reload(); overview.reload(); };
  return (
    <>
      <Block of={overview}>
        {({ data: d }) => (
          <div className="tiles">
            <Tile name="Não resolvidos" value={count(d.open_incidents)} />
            <Tile name="Resolvidos no período" value={count(d.resolved_incidents)} />
            <Tile name="MTTA" value={duration(d.mtta_minutes === null ? null : d.mtta_minutes * 60)} note="abertura até alguém reconhecer" />
            <Tile name="MTTR" value={duration(d.mttr_minutes === null ? null : d.mttr_minutes * 60)} note="só incidentes já resolvidos" />
          </div>
        )}
      </Block>
      <div className="grid">
        <Card title="Não resolvidos por severidade">
          <Block of={errors} empty={({ data }) => data.severities.every((s) => s.status === "RESOLVED")} nothing="Nenhum incidente em aberto.">
            {({ data }) => {
              const total = (level: string) => data.severities.filter((s) => s.severity === level && s.status !== "RESOLVED").reduce((n, s) => n + s.incidents, 0);
              return <Bars title="Não resolvidos por severidade" bars={["CRITICAL", "HIGH", "MEDIUM", "LOW"].map((s) => ({ name: label(s), value: total(s), shown: count(total(s)) }))} />;
            }}
          </Block>
        </Card>
        <Card title="Causa raiz registrada" hint="Incidentes resolvidos no período">
          <Block of={errors} empty={({ data }) => data.root_causes.length === 0} nothing="Nenhum incidente resolvido no período.">
            {({ data }) => <Bars title="Causa raiz registrada" bars={data.root_causes.map((r) => ({ name: r.code, value: r.incidents, shown: count(r.incidents), note: `MTTR ${duration(r.mttr_minutes === null ? null : r.mttr_minutes * 60)}` }))} />}
          </Block>
        </Card>
        <Card wide title="Incidentes" hint="Resolver exige causa raiz e prevenção" actions={
          <select aria-label="Estado do incidente" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Todos os estados</option>{["OPEN", "ACKNOWLEDGED", "RESOLVED"].map((s) => <option key={s} value={s}>{label(s)}</option>)}
          </select>
        }>
          <Block of={list} empty={(p) => p.items.length === 0} nothing="Nenhum incidente com estes filtros.">
            {(page) => (
              <>
                <div className="scroll">
                  <table>
                    <thead><tr><th>Título</th><th>Severidade</th><th>Estado</th><th className="num">Ocorrências</th><th>Aberto em</th><th>Runbook</th></tr></thead>
                    <tbody>{page.items.map((i) => (
                      <tr key={i.id}>
                        <td><button className="link" onClick={() => setOpen(i.id)}>{i.title}</button></td><td><Badge code={i.severity} /></td><td><Badge code={i.status} /></td>
                        <td className="num">{i.occurrences}</td><td>{at(i.opened_at)}</td><td>{i.runbook}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
                <div className="row more">
                  <button disabled={cursors.length === 0} onClick={() => setCursors(cursors.slice(0, -1))}>Anteriores</button>
                  <button disabled={!page.next_cursor} onClick={() => page.next_cursor && setCursors([...cursors, page.next_cursor])}>Próximos</button>
                </div>
              </>
            )}
          </Block>
        </Card>
      </div>
      {open && <Detail key={open} id={open} me={me} scope={scope} changed={refresh} close={() => setOpen(null)} />}
    </>
  );
}
