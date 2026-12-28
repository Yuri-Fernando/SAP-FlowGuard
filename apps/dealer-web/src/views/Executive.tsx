import type { ViewProps } from "../App";
import { type DealerRow, type Errors, type Stamped, useApi } from "../api";
import { Bars } from "../charts";
import { count, pct, shortMoney } from "../format";
import { Block, Card } from "../ui";

export function Executive({ query, scope }: ViewProps) {
  const funnel = useApi<Stamped<{ stage: string; orders: number }[]>>(`/dashboard/funnel?${query}`, scope);
  const dealers = useApi<Stamped<DealerRow[]>>(`/dashboard/dealers?${query}`, scope);
  const errors = useApi<Stamped<Errors>>(`/dashboard/errors?${query}`, scope);
  const regions = (rows: DealerRow[]) => {
    const sums = new Map<string, number>();
    for (const r of rows) sums.set(r.region, (sums.get(r.region) ?? 0) + r.gross_total);
    return [...sums].sort((a, b) => b[1] - a[1]);
  };
  return (
    <div className="grid">
      <Card title="Do pedido à fatura" hint="Pedidos do período que chegaram a cada etapa">
        <Block of={funnel} empty={({ data }) => !data[0]?.orders} nothing="Nenhum pedido no período.">
          {({ data }) => <Bars title="Do pedido à fatura" bars={data.map((s) => ({ name: s.stage, value: s.orders, shown: count(s.orders), note: `${pct(s.orders / (data[0]?.orders || 1))} dos pedidos` }))} />}
        </Block>
      </Card>
      <Card title="Valor pedido por região fictícia" hint="Total bruto no período">
        <Block of={dealers} empty={({ data }) => data.length === 0}>
          {({ data }) => <Bars title="Valor pedido por região" bars={regions(data).map(([name, value]) => ({ name, value, shown: shortMoney(value) }))} />}
        </Block>
      </Card>
      <Card wide title="Valor em risco por regra" hint="Valor do pedido, da fatura ou da diferença, conforme a regra. Um pedido em duas regras conta nas duas">
        <Block of={errors} empty={({ data }) => data.exceptions.length === 0} nothing="Nenhuma exceção aberta.">
          {({ data }) => <Bars title="Valor em risco por regra" bars={data.exceptions.map((e) => ({ name: `${e.rule_id} · ${e.action}`, value: e.amount_at_risk, shown: shortMoney(e.amount_at_risk), note: `${count(e.open)} exceções em ${count(e.orders)} pedidos` }))} />}
        </Block>
      </Card>
      <Card wide title="Desempenho por concessionária fictícia">
        <Block of={dealers} empty={({ data }) => data.length === 0}>
          {({ data }) => (
            <div className="scroll">
              <table>
                <thead><tr><th>Código</th><th>Nome</th><th>Região</th><th className="num">Pedidos</th><th className="num">Valor</th><th className="num">No prazo</th><th className="num">Em risco</th></tr></thead>
                <tbody>{data.map((d) => (
                  <tr key={d.dealer_id}><td>{d.code}</td><td>{d.name}</td><td>{d.region}</td><td className="num">{count(d.orders)}</td><td className="num">{shortMoney(d.gross_total)}</td><td className="num">{pct(d.on_time_delivery)}</td><td className="num">{shortMoney(d.amount_at_risk)}</td></tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </Block>
      </Card>
    </div>
  );
}
