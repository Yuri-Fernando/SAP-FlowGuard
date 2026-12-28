import { useEffect, useMemo, useState } from "react";
import type { ViewProps } from "../App";
import { type Order, type OrderRow, type Page, post, send, type TimelineEvent, useApi } from "../api";
import { at, label, money } from "../format";
import { Action, Badge, Block, Card, Drawer, Timeline } from "../ui";

const STATES = ["DRAFT", "VALIDATED", "CONFIRMED", "BACKORDER", "ALLOCATED", "SHIPPED", "DELIVERED", "CANCELLED"];

/** Qual ação cada estado aceita. A API é quem decide; aqui só se evita oferecer o impossível. */
const NEXT: Record<string, [path: string, name: string]> = {
  VALIDATED: ["confirm", "Confirmar"], CONFIRMED: ["allocate", "Alocar estoque"],
  BACKORDER: ["allocate", "Tentar alocar"], ALLOCATED: ["ship", "Expedir"], SHIPPED: ["deliver", "Registrar entrega"],
};
const CANCELLABLE = ["DRAFT", "VALIDATED", "CONFIRMED", "BACKORDER", "ALLOCATED"];

function Detail({ id, me, scope, changed, close }: { id: string; me: ViewProps["me"]; scope: string; changed: () => void; close: () => void }) {
  const order = useApi<Order>(`/orders/${id}`, scope, 5_000);
  const timeline = useApi<(TimelineEvent & { detail: object })[]>(`/orders/${id}/timeline`, scope, 5_000);
  const [reason, setReason] = useState("");
  const canWrite = me.permissions.includes("order:write");
  const refresh = () => {
    order.reload();
    timeline.reload();
    changed();
  };
  return (
    <Drawer title={order.data?.external_reference ?? "Pedido"} close={close}>
      <Block of={order}>
        {(o) => {
          const next = NEXT[o.status];
          // A chave muda com a revisão: repetir o clique é seguro, a próxima etapa é outro comando.
          const key = (action: string) => `portal-${action}-${o.id}-${o.revision}`;
          return (
            <>
              <dl className="facts">
                <dt>Estado</dt><dd data-testid="order-status"><Badge code={o.status} /></dd>
                <dt>Valor</dt><dd>{money(o.total)}</dd>
                <dt>Pedido em</dt><dd>{at(o.requested_at)}</dd>
                <dt>Origem</dt><dd>{o.origin}</dd>
                <dt>Documento SAP</dt><dd>{o.sap_document ?? "ainda não integrado"}</dd>
              </dl>
              {canWrite && (next || CANCELLABLE.includes(o.status)) && (
                <div className="row">
                  {next && (
                    <Action kind="primary" done={refresh}
                      run={() => next[0] === "allocate"
                        ? post("/allocations", { order_id: o.id }, key("allocate"))
                        : post(`/orders/${o.id}/${next[0]}`, undefined, key(next[0]))}>
                      {next[1]}
                    </Action>
                  )}
                  {CANCELLABLE.includes(o.status) && (
                    <>
                      <input aria-label="Motivo do cancelamento" placeholder="Motivo do cancelamento" value={reason}
                        onChange={(e) => setReason(e.target.value)} />
                      <Action done={refresh} disabled={reason.trim().length < 3}
                        run={() => post(`/orders/${o.id}/cancel`, { reason }, key("cancel"))}>Cancelar pedido</Action>
                    </>
                  )}
                </div>
              )}
              <h3>Itens</h3>
              <div className="scroll">
                <table>
                  <thead><tr><th>SKU</th><th>Produto</th><th className="num">Qtd.</th><th className="num">Reservado</th><th className="num">Total</th></tr></thead>
                  <tbody>{o.items.map((i) => (
                    <tr key={i.sku}><td>{i.sku}</td><td>{i.name}</td><td className="num">{i.qty}</td><td className="num">{i.qty_reserved}</td><td className="num">{money(i.line_total)}</td></tr>
                  ))}</tbody>
                </table>
              </div>
              <h3>Exceções</h3>
              {o.exceptions.length === 0 ? <p>Nenhuma divergência detectada.</p> : o.exceptions.map((e) => (
                <div className="note" key={e.exception_id}>
                  <div className="row"><b>{e.rule_id}</b><Badge code={e.severity} /><Badge code={e.status} /><span>{money(e.amount_at_risk)}</span></div>
                  <p>{e.evidence.detail}</p><p>{e.recommended_action}.</p>
                </div>
              ))}
              <h3>Integração com o SAP</h3>
              {o.jobs.length === 0 ? <p>Nenhum envio ainda. O worker publica após a confirmação.</p> : (
                <div className="scroll">
                  <table>
                    <thead><tr><th>Evento</th><th>Estado</th><th className="num">Tentativas</th><th>Erro</th><th>Correlação</th></tr></thead>
                    <tbody>{o.jobs.map((j) => (
                      <tr key={j.id}><td>{j.operation}</td><td><Badge code={j.status} /></td><td className="num">{j.attempts}</td><td>{j.last_error ?? "–"}</td><td><code>{j.correlation_id}</code></td></tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
              <h3>Linha do tempo</h3>
              <Block of={timeline}>{(events) => <Timeline events={events} />}</Block>
            </>
          );
        }}
      </Block>
    </Drawer>
  );
}

type Customer = { id: string; dealer_id: string; name: string };
type Stock = { sku: string; name: string; price: string; active: boolean; available: number };

function NewOrder({ me, dealer, created, close }: { me: ViewProps["me"]; dealer: string; created: (id: string) => void; close: () => void }) {
  const [target, setTarget] = useState(dealer || me.dealers[0]?.id || "");
  const customers = useApi<Customer[]>(`/customers?dealer_id=${target}`, target);
  const stock = useApi<Stock[]>(`/stock?dealer_id=${target}&limit=100`, target);
  const [customer, setCustomer] = useState("");
  const [sku, setSku] = useState("");
  const [qty, setQty] = useState(1);
  const [reference] = useState(() => `WEB-${Date.now().toString(36).toUpperCase()}`);
  const product = stock.data?.find((s) => s.sku === sku);
  const cents = product ? Math.round(Number(product.price) * 100) * qty : 0;
  useEffect(() => { setCustomer(""); setSku(""); }, [target]);
  const run = async () => {
    const order = await post<{ id: string }>("/orders", {
      dealer_id: target, customer_id: customer, external_reference: reference, currency: "BRL",
      declared_total: (cents / 100).toFixed(2), items: [{ sku, qty }],
    }, `portal-create-${reference}`);
    created(order.id);
  };
  return (
    <Drawer title="Novo pedido" close={close}>
      <p>Referência {reference}. O servidor recalcula o total; se não bater, recusa o pedido.</p>
      <form onSubmit={(e) => e.preventDefault()}>
        <label>Concessionária
          <select value={target} onChange={(e) => setTarget(e.target.value)}>{me.dealers.map((d) => <option key={d.id} value={d.id}>{d.code} · {d.name}</option>)}</select>
        </label>
        <label>Cliente
          <select value={customer} onChange={(e) => setCustomer(e.target.value)}><option value="">Escolha</option>{customers.data?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
        </label>
        <label>Produto
          <select value={sku} onChange={(e) => setSku(e.target.value)}><option value="">Escolha</option>{stock.data?.filter((s) => s.active).map((s) => <option key={s.sku} value={s.sku}>{s.sku} · {s.name} · {s.available} disponíveis</option>)}</select>
        </label>
        <label>Quantidade
          <input type="number" min={1} max={10000} value={qty} onChange={(e) => setQty(Math.max(1, Math.trunc(Number(e.target.value)) || 1))} />
        </label>
        <p>Total: <b>{money(cents / 100)}</b></p>
        <div><Action kind="primary" run={run} disabled={!customer || !sku}>Criar pedido</Action></div>
      </form>
    </Drawer>
  );
}

export function Orders({ me, filters, scope }: ViewProps) {
  const [status, setStatus] = useState("");
  const [cursors, setCursors] = useState<string[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const base = useMemo(() => {
    const params = new URLSearchParams();
    if (filters.dealer) params.set("dealer_id", filters.dealer);
    if (status) params.set("status", status);
    // O período conta a partir do relógio da base, que é o mesmo dos indicadores.
    const now = new Date(me.dataset?.anchor ?? Date.now()).getTime();
    params.set("from", new Date(now - parseInt(filters.period, 10) * 86_400_000).toISOString());
    return params.toString();
  }, [filters, status, me.dataset]);
  useEffect(() => setCursors([]), [base]);
  const cursor = cursors.at(-1);
  const orders = useApi<Page<OrderRow>>(`/orders?${base}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`, scope);

  const download = async () => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await (await send(`/orders/export.csv?${base}`)).blob());
    link.download = "pedidos.csv";
    link.click();
    URL.revokeObjectURL(link.href);
  };
  return (
    <Card title="Pedidos" hint="Mais recentes primeiro" actions={
      <div className="row">
        <select aria-label="Estado do pedido" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">Todos os estados</option>{STATES.map((s) => <option key={s} value={s}>{label(s)}</option>)}
        </select>
        <Action run={download}>Exportar CSV</Action>
        {me.permissions.includes("order:write") && <button className="primary" onClick={() => setCreating(true)}>Novo pedido</button>}
      </div>
    }>
      <Block of={orders} empty={(p) => p.items.length === 0} nothing="Nenhum pedido com estes filtros.">
        {(page) => (
          <>
            <div className="scroll">
              <table>
                <thead><tr><th>Referência</th><th>Concessionária</th><th>Estado</th><th className="num">Valor</th><th>Pedido em</th><th>Origem</th><th>Documento SAP</th></tr></thead>
                <tbody>{page.items.map((o) => (
                  <tr key={o.id}>
                    <td><button className="link" onClick={() => setOpen(o.id)}>{o.external_reference}</button></td>
                    <td>{o.dealer_code}</td><td><Badge code={o.status} /></td><td className="num">{money(o.total)}</td>
                    <td>{at(o.requested_at)}</td><td>{o.origin}</td><td>{o.sap_document ?? "–"}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
            <div className="row more">
              <button disabled={cursors.length === 0} onClick={() => setCursors(cursors.slice(0, -1))}>Anteriores</button>
              <button disabled={!page.next_cursor} onClick={() => page.next_cursor && setCursors([...cursors, page.next_cursor])}>Próximos</button>
              <span>Página {cursors.length + 1}</span>
            </div>
          </>
        )}
      </Block>
      {open && <Detail key={open} id={open} me={me} scope={scope} changed={orders.reload} close={() => setOpen(null)} />}
      {creating && <NewOrder me={me} dealer={filters.dealer} close={() => setCreating(false)}
        created={(id) => { setCreating(false); setOpen(id); orders.reload(); }} />}
    </Card>
  );
}
