import type { ViewProps } from "../App";
import { type Health, type Overview as Data, type Stamped, useApi } from "../api";
import { LineChart } from "../charts";
import { at, count, day, duration, pct, short, shortMoney } from "../format";
import { Block, Card, Tile } from "../ui";

type Bucket = { bucket: string; orders: number; deliveries: number; incidents: number };

export function Overview({ query, scope }: ViewProps) {
  const overview = useApi<Stamped<Data>>(`/dashboard/overview?${query}`, scope);
  const group = query.startsWith("period=90d") ? "week" : "day";
  const series = useApi<Stamped<Bucket[]>>(`/dashboard/timeseries?${query}&group_by=${group}`, scope);
  const health = useApi<Health>("/integrations/health", scope);
  const upstream = health.data?.traffic;
  return (
    <>
      <Block of={overview} empty={({ data }) => data.order_count === 0} nothing="Nenhum pedido neste período.">
        {({ data: d, as_of }) => (
          <>
            <p className="asof">Calculado no banco em {at(as_of)} (relógio da base sintética)</p>
            <div className="tiles">
              <Tile name="Pedidos" value={count(d.order_count)} note={`${shortMoney(d.gross_total)} no total`} />
              <Tile name="Faturados" value={count(d.billed_orders)} />
              <Tile name="Em aberto" value={count(d.open_orders)} note={`${count(d.backorders)} sem estoque`} />
              <Tile name="Fila de integração" value={count(d.integration_backlog)}
                note={d.backlog_age_seconds === null ? "nada esperando" : `mais antigo há ${duration(d.backlog_age_seconds)}`} />
              <Tile name="Entregas no prazo" value={pct(d.on_time_delivery)} note={`de ${count(d.deliveries_completed)} concluídas`} />
              <Tile name="Taxa de exceção" value={pct(d.exception_rate)}
                note={`${count(d.orders_with_exception)} de ${count(d.eligible_orders)} pedidos`} />
              <Tile name="Disponibilidade do SAP" value={pct(upstream?.availability)}
                note={upstream ? `minutos com menos de 1% de falha, em ${upstream.window_minutes / 60} h` : undefined} />
              <Tile name="MTTR" value={duration(d.mttr_minutes === null ? null : d.mttr_minutes * 60)}
                note={`${count(d.resolved_incidents)} incidentes resolvidos`} />
            </div>
          </>
        )}
      </Block>
      <div className="grid">
        <Card title="Pedidos e entregas" hint={`Por ${group === "day" ? "dia" : "semana"}, data do pedido e da entrega`} wide>
          <Block of={series} empty={({ data }) => data.length === 0}>
            {({ data }) => (
              <LineChart title="Pedidos e entregas" labels={data.map((b) => day(b.bucket))} format={count} axis={short}
                series={[
                  { name: "Pedidos", slot: 1, values: data.map((b) => b.orders) },
                  { name: "Entregas", slot: 2, values: data.map((b) => b.deliveries) },
                ]} />
            )}
          </Block>
        </Card>
        <Card title="Incidentes abertos" hint={`Por ${group === "day" ? "dia" : "semana"}, data de abertura. A primeira detecção abre de uma vez tudo o que já existia na carga`} wide>
          <Block of={series} empty={({ data }) => data.length === 0}>
            {({ data }) => (
              <LineChart title="Incidentes abertos" labels={data.map((b) => day(b.bucket))} format={count} axis={short}
                series={[{ name: "Incidentes", slot: 1, values: data.map((b) => b.incidents) }]} />
            )}
          </Block>
        </Card>
      </div>
    </>
  );
}
