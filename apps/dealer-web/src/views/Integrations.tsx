import { useState } from "react";
import type { ViewProps } from "../App";
import { type Approval, type Health, type Job, type Page, post, useApi } from "../api";
import { Bars, LineChart } from "../charts";
import { at, count, duration, label, ms, pct, short } from "../format";
import { Action, Badge, Block, Card, Tile } from "../ui";

const CIRCUIT: Record<string, string> = { closed: "Fechado", open: "Aberto", "half-open": "Em teste", unknown: "Sem worker" };
const MEANING: Record<string, string> = {
  closed: "o worker está chamando o SAP", open: "o worker parou de chamar o SAP",
  "half-open": "uma chamada de teste por vez", unknown: "nenhum worker nos últimos 30 s",
};
const JOBS = ["PENDING", "IN_PROGRESS", "RETRY", "UNKNOWN", "SUCCEEDED", "DEAD"];

function Queue({ me, filters, scope, changed }: ViewProps & { changed: () => void }) {
  const [status, setStatus] = useState("DEAD");
  const [reason, setReason] = useState("");
  const dealer = filters.dealer ? `&dealer_id=${filters.dealer}` : "";
  const jobs = useApi<Page<Job>>(`/integrations/jobs?limit=15${dealer}${status ? `&status=${status}` : ""}`, scope, 10_000);
  const manager = me.permissions.includes("integration:manage");
  return (
    <Card wide title="Fila de integração" hint="Quinze mais recentes. Reenviar exige administração e um motivo, que vai para a auditoria."
      actions={
        <div className="row">
          {manager && <input aria-label="Motivo do reenvio" placeholder="Motivo do reenvio" value={reason} onChange={(e) => setReason(e.target.value)} />}
          <select aria-label="Estado do job" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Todos os estados</option>{JOBS.map((s) => <option key={s} value={s}>{label(s)}</option>)}
          </select>
        </div>
      }>
      <Block of={jobs} empty={(p) => p.items.length === 0} nothing="Nenhum job neste estado.">
        {(page) => (
          <div className="scroll">
            <table>
              <thead><tr><th>Criado em</th><th>Evento</th><th>Estado</th><th className="num">Tentativas</th><th>Último erro</th><th>Correlação</th><th>Origem</th>{manager && <th />}</tr></thead>
              <tbody>{page.items.map((j) => (
                <tr key={j.id}>
                  <td>{at(j.created_at)}</td><td>{j.operation}</td><td><Badge code={j.status} /></td><td className="num">{j.attempts}</td>
                  <td>{j.last_error ?? "–"}</td><td><code>{j.correlation_id}</code></td><td>{j.synthetic ? "carga sintética" : "execução local"}</td>
                  {manager && <td>{j.status === "DEAD" && (
                    <Action disabled={reason.trim().length < 3} done={() => { jobs.reload(); changed(); }}
                      run={() => post(`/integrations/jobs/${j.id}/redrive`, { reason })}>Reenviar</Action>
                  )}</td>}
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </Block>
    </Card>
  );
}

function Approvals({ me, filters, scope }: ViewProps) {
  const approvals = useApi<Approval[]>(`/approvals${filters.dealer ? `?dealer_id=${filters.dealer}` : ""}`, scope);
  const [reason, setReason] = useState("");
  const reviewer = me.permissions.includes("approval:decide");
  const decide = (a: Approval, decision: string) => post(`/approvals/${a.approval_id}/decision`, { decision, reason });
  return (
    <Card wide title="Aprovações de escrita" hint="Cada aprovação vale para um comando exato, uma vez, e quem pede não aprova."
      actions={reviewer && <input aria-label="Motivo da decisão" placeholder="Motivo da decisão" value={reason} onChange={(e) => setReason(e.target.value)} />}>
      <Block of={approvals} empty={(a) => a.length === 0} nothing="Nenhuma aprovação pedida.">
        {(rows) => (
          <div className="scroll">
            <table>
              <thead><tr><th>Pedida em</th><th>Ação</th><th>Recurso</th><th>Quem pediu</th><th>Estado</th><th>Vale até</th>{reviewer && <th />}</tr></thead>
              <tbody>{rows.map((a) => (
                <tr key={a.approval_id}>
                  <td>{at(a.requested_at)}</td><td>{a.action}</td><td>{a.resource_id ?? "–"}</td><td>{a.requested_by}</td>
                  <td><Badge code={a.state} text={a.state === "PENDING" ? "Aguardando decisão" : undefined} /></td><td>{at(a.expires_at)}</td>
                  {reviewer && <td>{a.state === "PENDING" && (
                    <div className="row">
                      <Action disabled={reason.trim().length < 3} run={() => decide(a, "APPROVE")} done={approvals.reload}>Aprovar</Action>
                      <Action disabled={reason.trim().length < 3} run={() => decide(a, "REJECT")} done={approvals.reload}>Recusar</Action>
                    </div>
                  )}</td>}
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </Block>
    </Card>
  );
}

export function Integrations(props: ViewProps) {
  const health = useApi<Health>("/integrations/health", props.scope, 10_000);
  return (
    <>
      <Block of={health}>
        {({ mode, write_target, circuit, workers, capabilities, traffic: t, queue }) => (
          <>
            <p className="asof">
              Janela de {t.window_minutes / 60} h{t.has_synthetic && ", inclui chamadas da carga sintética"} · última chamada {at(t.last_call_at)}
            </p>
            <div className="tiles">
              <Tile name="Modo do provedor" value={mode} note={`escritas vão para: ${write_target}`} />
              <Tile name="Circuit breaker" value={CIRCUIT[circuit] ?? circuit} note={`${MEANING[circuit] ?? ""} · ${count(workers.alive)} ativo(s)`} />
              <Tile name="Disponibilidade" value={pct(t.availability)} note={`${count(t.failed_calls)} falhas em ${count(t.calls)} chamadas`} />
              <Tile name="Latência p50" value={ms(t.p50_ms)} />
              <Tile name="Latência p95" value={ms(t.p95_ms)} />
              <Tile name="Latência p99" value={ms(t.p99_ms)} />
              <Tile name="Fila" value={count(queue.integration_backlog)} note={queue.backlog_age_seconds === null ? "nada esperando" : `mais antigo há ${duration(queue.backlog_age_seconds)}`} />
              <Tile name="Fila morta (DLQ)" value={count(queue.dead_letters)} note={`último envio local: ${at(queue.last_live_sync)}`} />
            </div>
            <div className="grid">
              <Card title="Chamadas ao SAP" hint="A cada 30 minutos">
                <LineChart title="Chamadas ao SAP" labels={t.series.map((s) => s.bucket)} format={count} axis={short} series={[
                  { name: "Total", slot: 1, values: t.series.map((s) => s.calls) },
                  { name: "Com falha", slot: 2, values: t.series.map((s) => s.failed) },
                ]} />
              </Card>
              <Card title="Latência p95" hint="Milissegundos, a cada 30 minutos">
                <LineChart title="Latência p95" labels={t.series.map((s) => s.bucket)} format={ms} axis={short}
                  series={[{ name: "p95", slot: 1, values: t.series.map((s) => s.p95_ms) }]} />
              </Card>
              <Card title="Chamadas por resposta HTTP" hint="Na mesma janela">
                <Bars title="Chamadas por resposta HTTP" bars={t.codes.map((c) => ({ name: c.status, value: c.calls, shown: count(c.calls), note: `${pct(c.calls / t.calls)} das chamadas` }))} />
              </Card>
              <Card title="O que este provedor sabe fazer" hint="Informado pelo próprio adaptador">
                <ul className="checks">
                  {Object.entries(capabilities).filter(([k, v]) => typeof v === "boolean" && k !== "healthy").map(([k, v]) => (
                    <li key={k}>{k.replaceAll("_", " ")}: <b>{v ? "sim" : "não"}</b></li>
                  ))}
                </ul>
              </Card>
            </div>
          </>
        )}
      </Block>
      <div className="grid" style={{ marginTop: 12 }}>
        <Queue {...props} changed={health.reload} />
        <Approvals {...props} />
      </div>
    </>
  );
}
